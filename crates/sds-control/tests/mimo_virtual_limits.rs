//! Virtual limits over the wire (`channels.virtual_limits`, `channels.reference_limits`):
//! a ceiling on a linear combination of the controls reaches the run, acts, aborts and is
//! recorded; the limited motions beside a reference are read and held to the setup; and
//! each one that cannot be used is refused by name. Simulator runs on synthetic data.

mod support;

use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_reference::rigid::{RigidBodyGeometry, Sensor, DOF_LABELS};
use hertzforge_sdm::{HermitianStack, C64};
use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{options, serve, Client};

/// Every run here is unpaced and takes seconds; a wait this long means a failure.
const LONG: Duration = Duration::from_secs(90);
const FS: f64 = 4096.0;
const NPTS: usize = 2048;
const BAND: (f64, f64) = (160.0, 1500.0);

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

fn real_options() -> ServiceOptions {
    let mut o = options(
        no_driver(),
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    );
    o.mimo_driver = None;
    o
}

fn row(index: u32, role: &str, description: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": description,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": if units == "V" { 1000 } else { 100 },
        "range_max": if units == "V" { 10 } else { 5000 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// `controls` control rows, then `monitors` monitor rows, then `drives` drive rows,
/// indexed from 1 in that order.
fn table(controls: u32, monitors: u32, drives: u32) -> Value {
    let mut rows = Vec::new();
    let mut k = 1;
    for i in 0..controls {
        rows.push(row(k, "control", &format!("Control {}", i + 1)));
        k += 1;
    }
    for i in 0..monitors {
        rows.push(row(k, "monitor", &format!("Monitor {}", i + 1)));
        k += 1;
    }
    for i in 0..drives {
        rows.push(row(k, "drive", &format!("Shaker {}", i + 1)));
        k += 1;
    }
    Value::from(rows)
}

struct Rng(u64);

impl Rng {
    fn sym(&mut self) -> f64 {
        self.0 = self
            .0
            .wrapping_mul(6_364_136_223_846_793_005)
            .wrapping_add(1_442_695_040_888_963_407);
        2.0 * ((self.0 >> 11) as f64 / (1u64 << 53) as f64) - 1.0
    }
}

/// A reference on the band's lines for the plant's first `n` responses: `H X H^H`
/// with a partially coherent drive of `vrms` per drive (reachable), plus
/// `unreachable` times the mean diagonal as an independent part on each control
/// (which no drive can produce when controls outnumber drives).
fn reference(plant: StandardPlant, n: usize, vrms: f64, unreachable: f64) -> Value {
    let p = plant.build();
    let df = FS / NPTS as f64;
    let lines = NPTS / 2 + 1;
    let h = p.model.analytic_frf(lines, df, FS);
    let nd = h.cols();
    let (lo, hi) = (
        (BAND.0 / df).round() as usize,
        (BAND.1 / df).round() as usize + 1,
    );
    let bw = (hi - lo) as f64 * df;
    let mut rng = Rng(0xD21E ^ 0x9E37_79B9_7F4A_7C15);
    let a: Vec<C64> = (0..nd * nd)
        .map(|_| C64::new(rng.sym(), rng.sym()))
        .collect();
    let psd = vrms * vrms / bw;
    let x = |i: usize, j: usize| {
        let mut s = C64::new(0.0, 0.0);
        for k in 0..nd {
            s += a[i * nd + k] * a[j * nd + k].conj();
        }
        let mut v = s * (0.4 / nd as f64);
        if i == j {
            v += C64::new(0.6, 0.0);
        }
        v * psd
    };
    let (mut freqs, mut re, mut im) = (Vec::new(), Vec::new(), Vec::new());
    for line in lo..hi {
        freqs.push(line as f64 * df);
        let mut g = vec![C64::new(0.0, 0.0); n * n];
        for r in 0..n {
            for c in r..n {
                let mut acc = C64::new(0.0, 0.0);
                for pp in 0..nd {
                    for q in 0..nd {
                        acc += h.get(line, r, pp) * x(pp, q) * h.get(line, c, q).conj();
                    }
                }
                g[r * n + c] = acc;
            }
        }
        let mean = (0..n).map(|i| g[i * n + i].re).sum::<f64>() / n as f64;
        for r in 0..n {
            for c in r..n {
                let mut v = g[r * n + c];
                if r == c {
                    v += C64::new(unreachable * mean, 0.0);
                }
                re.push(v.re);
                im.push(if r == c { 0.0 } else { v.im });
            }
        }
    }
    assert_eq!(re.len(), freqs.len() * HermitianStack::packed_len(n));
    json!({"kind": "inline", "freqs_hz": freqs, "n": n, "re": re, "im": im})
}

/// A 4 by 4 setup on table rows 1 to 4 (controls) and 5 to 8 (drives).
fn setup(review: bool) -> Value {
    let mut s = json!({
        "title": "Four-Axis Random",
        "channels": {
            "controls": (1..=4).map(|c| json!({"channel": c, "alarm_db": [3, 3], "abort_db": [6, 6]})).collect::<Vec<_>>(),
            "drives": (5..=8).map(|d| json!({"channel": d, "ceiling_vrms": 5, "abort_vrms": null})).collect::<Vec<_>>(),
        },
        "space": {"kind": "physical"},
        "reference": reference(StandardPlant::Modal4x4, 4, 0.5, 0.0),
        "law": {"id": "pinv_closed", "params": {}},
        "estimation": {"fs_hz": FS, "n_pts": NPTS, "frames_per_loop": 16, "window": "hann",
                        "overlap": 0.5, "memory_loops": 4},
        "identification": {"level_db": -20, "frames": 64, "noise_frames": 16,
                           "coherence_floor": 0.5, "condition_limit": 1000, "review": review},
        "control": {"frf": "hold", "level_ramp_s": 0, "shutdown_ramp_s": 2, "max_loops_out": 5},
        "schedule": {"mode": "auto", "levels": [{"db": -6, "dwell_s": 600}, {"db": 0}],
                     "full_level_s": 600},
        "backend": {"kind": "sim"},
    });
    // A debug build of the linear algebra is many times slower than release; the
    // law's time budget is the design's in release and the whole loop in a debug
    // test run, as the service's own convergence tests have it (a 12 by 6 seed on
    // a loaded CI runner overran a quarter of the loop). A test of the budget sets
    // its own after this.
    if cfg!(debug_assertions) {
        s["control"]["law_budget"] = json!(1.0);
    }
    s
}

async fn controller(c: &mut Client, rows: Value) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

async fn wait_mimo(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| {
            e.topic() == "mimo_random.status" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

/// The run folder under the records root (one run each test).
fn run_folder(root: &Path) -> PathBuf {
    fn walk(dir: &Path) -> Option<PathBuf> {
        for e in std::fs::read_dir(dir).ok()?.flatten() {
            let p = e.path();
            if p.is_dir() {
                if p.join("setup.json").is_file() {
                    return Some(p);
                }
                if let Some(found) = walk(&p) {
                    return Some(found);
                }
            }
        }
        None
    }
    walk(root).expect("the run recorded its settings")
}

/// The run's folder once its record is written in full: the run reads as finished before that.
fn complete_run_folder(root: &Path) -> PathBuf {
    let folder = run_folder(root);
    let t0 = Instant::now();
    while !(folder.join("end.json").is_file()
        && read_json(&folder.join("run.json"))["complete"] == true)
    {
        assert!(
            t0.elapsed() < Duration::from_secs(120),
            "the record of {} did not complete",
            folder.display()
        );
        std::thread::sleep(Duration::from_millis(20));
    }
    folder
}

fn read_json(path: &Path) -> Value {
    serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
}

/// `[reason, field, message]` of each error of a refused setup.
fn errors(e: &Value) -> Vec<(String, String, String)> {
    let word = |i: &Value, k: &str| i[k].as_str().unwrap_or("").to_owned();
    e["detail"]["errors"]
        .as_array()
        .unwrap_or_else(|| panic!("{e}"))
        .iter()
        .map(|i| (word(i, "reason"), word(i, "field"), word(i, "message")))
        .collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_virtual_limit_that_cannot_be_used_is_refused_by_name() {
    let schema = Schema::load();
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, table(4, 0, 4)).await;
    let with = |rows: Value| {
        let mut s = setup(false);
        s["channels"]["virtual_limits"] = rows;
        s
    };
    let good = json!({"label": "Lean", "weights": [1, -1, 0, 0], "ceiling": 1.0});
    let changed = |key: &str, v: Value| {
        let mut r = good.clone();
        r[key] = v;
        json!([r])
    };
    // The shape: refused before the content is looked at, naming the member.
    for (rows, field) in [
        (json!([{"weights": [1, 0, 0, 0], "ceiling": 1}]), "label"),
        (json!([{"label": "A", "ceiling": 1}]), "weights"),
        (json!([{"label": "A", "weights": [1, 0, 0, 0]}]), "ceiling"),
        (changed("weights", json!([1, "x", 0, 0])), "weights"),
        (changed("weights", json!([1, null, 0, 0])), "weights"),
        (
            changed("ceiling", json!([[100, 1, 2], [200, 1]])),
            "ceiling",
        ),
        (changed("wieghts", json!([1])), "wieghts"),
    ] {
        let e = c
            .refused("mimo_random.setup", json!({"setup": with(rows)}))
            .await;
        assert_eq!(e["reason"], "bad_params", "{e}");
        assert!(e.to_string().contains(field), "{field}: {e}");
    }
    // The content: in the validation report.
    for (rows, words) in [
        (
            changed("weights", json!([1, -1, 0])),
            "3 weights for 4 controls",
        ),
        (
            changed("weights_im", json!([1])),
            "1 weights for 4 controls",
        ),
        (changed("weights", json!([0, 0, 0, 0])), "only zero weights"),
        (
            changed("weights", json!([1e200, 0, 0, 0])),
            "too large or too small",
        ),
        (
            changed("weights", json!([1e-200, 0, 0, 0])),
            "too large or too small",
        ),
        (changed("ceiling", json!(0)), "ceiling is above 0"),
        (changed("ceiling", json!(-1)), "ceiling is above 0"),
        (
            changed("ceiling", json!([[100, 1], [2000, 0]])),
            "not above 0",
        ),
        (
            changed("ceiling", json!([[200, 1], [100, 1]])),
            "rise from above 0",
        ),
        (
            changed("ceiling", json!([[100, 1], [1000, 1]])),
            "the whole band",
        ),
        (changed("abort_margin_db", json!(0)), "margin is above 0"),
        (json!([good, good]), "another virtual limit"),
        (changed("label", json!("Control 2")), "a control channel"),
    ] {
        let e = c
            .refused("mimo_random.setup", json!({"setup": with(rows)}))
            .await;
        assert_eq!(e["reason"], "setup_invalid", "{e}");
        schema.assert_valid(&e["detail"], Some("mimoValidation"));
        let r = errors(&e);
        assert!(
            r.iter().any(
                |(_, f, m)| f.starts_with("setup.channels.virtual_limits") && m.contains(words)
            ),
            "{words}: {r:?}"
        );
    }
    // The limited motions beside a reference need a reference file.
    let mut s = setup(false);
    s["channels"]["reference_limits"] = json!({"sha256": "0".repeat(64)});
    let e = c.refused("mimo_random.setup", json!({"setup": s})).await;
    let r = errors(&e);
    assert!(r[0].2.contains("beside a reference file"), "{r:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_virtual_limit_aborts_the_run_past_its_ceiling() {
    let o = real_options();
    let root = o.data_root.clone();
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, table(4, 0, 4)).await;
    let mut s = setup(false);
    // Far under the noise floor, which no drive can hold it to.
    s["channels"]["virtual_limits"] =
        json!([{"label": "Lean", "weights": [1, -1, 0, 0], "unit": "g", "ceiling": 1e-14}]);
    c.ok("mimo_random.setup", json!({"setup": s})).await;
    c.ok("mimo_random.start", json!({})).await;
    let done = wait_mimo(&mut c, "the limit abort", |d| {
        d["state"] == "finished" || d["phase"] == "full_level"
    })
    .await;
    Schema::load().assert_valid(&done, Some("mimoStatus"));
    let trip = &done["end"]["trip"];
    assert_eq!(trip["kind"], "envelope", "{done}");
    assert_eq!(trip["virtual_limit"], "Lean", "{done}");
    assert!(trip["worst_db"].as_f64().unwrap() > 3.0, "{done}");
    assert!(
        done["end"]["message"].as_str().unwrap().contains("Lean"),
        "{done}"
    );
    let end = read_json(&complete_run_folder(&root).join("end.json"));
    assert!(end.to_string().contains("Lean"), "{end}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_virtual_limit_is_shown_before_arming_and_recorded_with_where_it_acted() {
    let schema = Schema::load();
    let o = real_options();
    let root = o.data_root.clone();
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, table(4, 0, 4)).await;
    let mut s = setup(false);
    // Control 1 held to 1 dB under its own reference on six lines, and far above
    // everywhere else.
    let freqs: Vec<f64> = s["reference"]["freqs_hz"]
        .as_array()
        .unwrap()
        .iter()
        .map(|f| f.as_f64().unwrap())
        .collect();
    let per = HermitianStack::packed_len(4);
    let own = |k: usize| s["reference"]["re"][k * per].as_f64().unwrap();
    let high = (0..freqs.len()).map(own).fold(0.0, f64::max) * 1e3;
    let held = 100..106;
    let points: Vec<Value> = freqs
        .iter()
        .enumerate()
        .map(|(k, f)| {
            json!([
                f,
                if held.contains(&k) {
                    own(k) * 0.794
                } else {
                    high
                }
            ])
        })
        .collect();
    s["channels"]["virtual_limits"] = json!([
        {"label": "One", "weights": [1, 0, 0, 0], "unit": "g", "ceiling": points, "abort_margin_db": 6},
        {"label": "Never", "weights": [0.5, 0, 0, 0], "weights_im": [0, 0.5, 0, 0], "unit": "g", "ceiling": high}]);
    schema.assert_valid(&s, Some("mimoSetup"));
    let set = c.ok("mimo_random.setup", json!({"setup": s})).await;
    schema.assert_valid(&set["validation"], Some("mimoValidation"));
    let shown = &set["validation"]["virtual_limits"];
    assert_eq!(shown[0]["label"], "One", "{shown}");
    assert_eq!(shown[0]["source"], "setup");
    assert_eq!(shown[1]["weights_im"], json!([0, 0.5, 0, 0]));
    c.ok("mimo_random.start", json!({})).await;
    c.ok(
        "mimo_random.subscribe",
        json!({"rate_hz": 2, "plots": [{"id": "err", "quantity": "control_error"}]}),
    )
    .await;
    let full = wait_mimo(&mut c, "full level", |d| {
        assert_ne!(d["state"], "finished", "{d}");
        d["phase"] == "full_level"
    })
    .await;
    // The prediction said so beforehand, in the words of every test type's review.
    let said = &full["prediction"]["limits"];
    let active = format!(
        "Limit will be active from {} to {} Hz: it holds the drive down on 6 lines",
        sds_control::review::words(freqs[100]),
        sds_control::review::words(freqs[105])
    );
    assert_eq!(said[0]["description"], "One", "{said}");
    assert!(said[0]["channel"].is_null());
    assert_eq!(said[0]["mark"], "limiting");
    assert!(
        said[0]["words"].as_str().unwrap().starts_with(&active),
        "{active}: {said}"
    );
    assert_eq!(said[1]["mark"], "plain", "{said}");
    let never = said[1]["words"].as_str().unwrap();
    assert!(never.starts_with("Limit will not be active: "), "{said}");
    // Enough loops at full level for its spectra to have been measured.
    let until = full["loop"].as_u64().unwrap() + 20;
    wait_mimo(&mut c, "loops at full level", |d| {
        assert_ne!(d["state"], "finished", "{d}");
        d["loop"].as_u64().unwrap_or(0) >= until
    })
    .await;
    // The control error: on the six lines the limit takes the controls' place, its own error near
    // 0 where control 1 is 1 dB under its reference.
    let i = c
        .wait_for("the limit holding", LONG, |e| {
            e.topic() == "mimo_random.data"
                && e.data()["plots"][0]["views"][0]["regions"]
                    .as_array()
                    .is_some_and(|r| r.iter().any(|r| r["label"] == "One Limit Active"))
        })
        .await;
    let e = &c.events[i];
    schema.assert_valid(e.data(), Some("mimoData"));
    let view = &e.data()["plots"][0]["views"][0];
    let curve = |name: &str, of: &str| -> Vec<f64> {
        let s = view["series"].as_array().unwrap();
        let s = s.iter().find(|s| s["name"] == name);
        let s = s.unwrap_or_else(|| panic!("{name}: {}", view["series"]));
        let a = e.decoded.as_ref().unwrap();
        a.array(&s[of]).unwrap().to_f64()
    };
    let (x, limit) = (
        curve("Active limit: One", "x"),
        curve("Active limit: One", "y"),
    );
    let on: Vec<usize> = (0..x.len()).filter(|k| !limit[*k].is_nan()).collect();
    let wanted = |k: &usize| freqs[held.clone()].iter().any(|f| (f - x[*k]).abs() < 1e-6);
    assert!(!on.is_empty() && on.iter().all(wanted), "{on:?} {x:?}");
    let mean = on.iter().map(|k| limit[*k]).sum::<f64>() / on.len() as f64;
    assert!(mean.abs() < 1.0, "{mean} dB on {on:?}");
    let first = curve(view["series"][0]["name"].as_str().unwrap(), "y");
    assert!(on.iter().all(|k| first[*k].is_nan()));
    assert!(first.iter().any(|y| y.is_finite()));
    c.ok("mimo_random.stop", json!({})).await;
    let done = wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_stop", "{done}");
    let run = complete_run_folder(&root);
    let recorded = read_json(&run.join("setup.json"));
    assert_eq!(
        &recorded["resolved"]["channels"]["virtual_limits"], shown,
        "the record states what the operator was shown"
    );
    let controller = &recorded["resolved"]["controller"]["virtual_limits"];
    assert_eq!(controller[0]["label"], "One", "{controller}");
    // The result written at the run's end: the weights, the ceiling, the loops each
    // limit acted on per line, and what it measured.
    let d = read_json(&run.join("results/virtual_limits.json"));
    assert_eq!(d["kind"], "virtual_limits");
    assert_eq!(d["channels"]["responses"], json!(["One", "Never"]));
    assert_eq!(array(&run, &d, "weights"), {
        let mut w = vec![0.0; 16];
        (w[0], w[8], w[11]) = (1.0, 0.5, 0.5);
        w
    });
    let lines = freqs.len();
    let acted = array(&run, &d, "loops_acted");
    let on: Vec<usize> = (0..lines).filter(|&k| acted[k] > 0.0).collect();
    assert!(
        !on.is_empty() && on.iter().all(|k| held.contains(k)),
        "{on:?}"
    );
    assert!(acted[lines..].iter().all(|x| *x == 0.0));
    assert_eq!(d["limits"][0]["lines_acted"], on.len());
    assert_eq!(d["limits"][1]["lines_acted"], 0);
    let ceiling = array(&run, &d, "ceiling");
    let highest = array(&run, &d, "psd_highest");
    for k in 0..lines {
        assert!((ceiling[k] / points[k][1].as_f64().unwrap() - 1.0).abs() < 1e-9);
        assert!(highest[k].is_finite() && highest[k] > 0.0);
    }
    // Each loop's own line says which limit acted, and on what lines.
    let said = std::fs::read_to_string(run.join("results/drive_spectra.jsonl")).unwrap();
    assert!(said
        .lines()
        .any(|l| l.contains("\"virtual_limits\"") && l.contains("\"One\"")));
    assert!(!said.contains("\"Never\""));
}

/// One of a result's arrays as numbers, a complex value as its two parts.
fn array(run: &Path, d: &Value, name: &str) -> Vec<f64> {
    let a = d["arrays"]
        .as_array()
        .unwrap()
        .iter()
        .find(|a| a["name"] == name)
        .unwrap_or_else(|| panic!("no {name}: {d}"));
    let n: u64 = a["shape"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_u64().unwrap())
        .product();
    let each = if a["dtype"] == "c16" { 2 } else { 1 };
    let from = a["offset"].as_u64().unwrap() as usize;
    let file = run
        .join("results")
        .join(format!("{}.bin", d["name"].as_str().unwrap()));
    let bytes = std::fs::read(file).unwrap();
    bytes[from..from + 8 * each * n as usize]
        .as_chunks::<8>()
        .0
        .iter()
        .map(|b| f64::from_le_bytes(*b))
        .collect()
}

/// Four corners of a plate, three axes each.
fn sensors() -> Vec<Sensor> {
    let mut out = Vec::new();
    for (i, (x, y)) in [(20.0, 14.0), (-20.0, 14.0), (-20.0, -14.0), (20.0, -14.0)]
        .into_iter()
        .enumerate()
    {
        for (axis, direction) in [
            ("X", [1.0, 0.0, 0.0]),
            ("Y", [0.0, 1.0, 0.0]),
            ("Z", [0.0, 0.0, 1.0]),
        ] {
            out.push(Sensor {
                label: format!("Corner {} {axis}", i + 1),
                position: [x, y, 2.0],
                direction,
            });
        }
    }
    out
}

/// Twelve controls named as [`sensors`] are, then six drives.
fn corner_table() -> Value {
    let mut rows = table(12, 0, 6);
    for (row, s) in rows.as_array_mut().unwrap().iter_mut().zip(sensors()) {
        row["description"] = json!(s.label);
    }
    rows
}

const RAD: &str = "rad/s**2";

/// The transformation of [`sensors`] with rotations in [`RAD`], six rows by twelve.
fn transformation() -> Vec<f64> {
    let fit = RigidBodyGeometry {
        sensors: sensors(),
        reference_point: [0.0; 3],
        sensor_unit: "g".into(),
        length_unit: "in".into(),
    }
    .fit()
    .unwrap();
    // One g at one inch, in rad/s^2.
    let scale = 9.80665 / 0.0254;
    (0..72)
        .map(|k| {
            let w = fit.transformation.matrix.get(0, k / 12, k % 12).re;
            if k >= 36 {
                w * scale
            } else {
                w
            }
        })
        .collect()
}

/// A reference folder for X, Y, Z, RX and RY as the analysis side writes one: the
/// reference, and beside it the table's motions with RZ limited to `ceiling`. Answers
/// the reference's hash.
fn table_reference(dir: &Path, ceiling: f64) -> String {
    let df = FS / NPTS as f64;
    let lines = ((FS / 2.56) / df + 1e-9).floor() as usize + 1;
    let (lo, hi) = ((BAND.0 / df) as usize, (BAND.1 / df) as usize + 1);
    let n = 5;
    let mut data = Vec::new();
    for line in 0..lines {
        for r in 0..n {
            for c in r..n {
                let on = r == c && (lo..hi).contains(&line);
                data.push(C64::new(if on { 1e-6 } else { 0.0 }, 0.0));
            }
        }
    }
    let (r, _) = hertzforge_reference::Reference::from_parts(
        hertzforge_reference::ReferenceParts {
            sdm: HermitianStack::from_packed(lines, n, data).unwrap(),
            df_hz: df,
            band: (lo, hi),
            labels: DOF_LABELS[..n].iter().map(|d| (*d).to_owned()).collect(),
            unit: "g".into(),
            tolerances: hertzforge_sdm::law::Tolerances::none(lines, n),
            response_transformation: None,
            drive_transformation: None,
            provenance: hertzforge_reference::Provenance::new(
                hertzforge_reference::Method::Breakpoints,
                "the wire test's table motions",
            ),
        },
        None,
    )
    .unwrap();
    hertzforge_reference::native::write(&r, dir).unwrap();
    let hash = hertzforge_reference::native::content_hash(
        &std::fs::read(dir.join("reference.bin")).unwrap(),
    );
    let f: Vec<f64> = (lo..hi).map(|l| l as f64 * df).collect();
    let motions = json!({
        "content_hash": hash,
        "sensors": sensors(), "reference_point": [0, 0, 0],
        "sensor_unit": "g", "length_unit": "in",
        "units": {"X": "g", "Y": "g", "Z": "g", "RX": RAD, "RY": RAD, "RZ": RAD},
        "states": {"X": "specified", "Y": "specified", "Z": "specified",
                   "RX": "specified", "RY": "specified", "RZ": "limited"},
        "source": "synthetic", "ceilings_psd": {"RZ": vec![ceiling; f.len()]},
        "frequencies_hz": f, "free_highest_psd": {}, "findings": [],
        "limited_motions": {"RZ": {"weights": transformation()[60..], "unit": RAD}},
    });
    write_motions(dir, &motions);
    hash.trim_start_matches("sha256:").to_owned()
}

fn write_motions(dir: &Path, v: &Value) {
    std::fs::write(dir.join("table_coordinates.json"), v.to_string()).unwrap();
}

/// The setup with the file's present hash: 12 controls, 6 drives, five motions.
fn table_setup(dir: &Path, reference: &str) -> Value {
    let bytes = std::fs::read(dir.join("table_coordinates.json")).unwrap();
    let hash = hertzforge_reference::native::content_hash(&bytes);
    let mut s = setup(true);
    s["channels"] = json!({
        "controls": (1..=12).map(|c| json!({"channel": c})).collect::<Vec<_>>(),
        "drives": (13..=18).map(|d| json!({"channel": d, "ceiling_vrms": 5})).collect::<Vec<_>>(),
        "reference_limits": {"sha256": hash.trim_start_matches("sha256:"), "abort_margin_db": 4},
    });
    s["space"] = json!({"kind": "virtual", "dofs": DOF_LABELS[..5],
        "response_transform": {"rows": 5, "cols": 12, "values": transformation()[..60]}});
    s["reference"] =
        json!({"kind": "file", "path": dir.display().to_string(), "sha256": reference});
    s
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_limited_motions_beside_a_reference_are_held_and_a_mismatch_is_refused() {
    let schema = Schema::load();
    let o = real_options();
    let root = o.data_root.clone();
    let svc = Service::with_options(o);
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, corner_table()).await;
    let dir = std::env::temp_dir().join(format!("sds-mimo-table-motions-{}", std::process::id()));
    let reference = table_reference(&dir, 40.0);
    let good = read_json(&dir.join("table_coordinates.json"));

    // Each file that is not this setup's is refused, in words.
    type Change = fn(&mut Value, &mut Value);
    let cases: [(Change, &str); 12] = [
        (
            |m, _| m["content_hash"] = json!("sha256:00"),
            "another reference",
        ),
        (
            |m, _| m["sensors"] = json!([]),
            "0 sensors and the setup 12 controls",
        ),
        (
            |m, _| m["sensors"][4]["position"] = json!([-10, 14, 2]),
            "other weights",
        ),
        (|m, _| m["units"]["RX"] = json!("g/in"), "other weights"),
        (|m, _| m["units"]["RZ"] = json!("furlong"), "\"furlong\""),
        (|m, _| m["sensor_unit"] = json!("m/s**2"), "another unit"),
        (|m, _| m["states"]["RZ"] = json!("free"), "limits no motion"),
        (|m, _| m["ceilings_psd"] = json!({}), "no ceiling"),
        (|m, _| m["ceilings_psd"]["RZ"][3] = json!(0), "not above 0"),
        (
            |m, _| m["ceilings_psd"]["RZ"] = json!("high"),
            "not a list of numbers",
        ),
        (
            |_, s| s["channels"]["reference_limits"]["sha256"] = json!("0".repeat(64)),
            "choose it again",
        ),
        (
            |_, s| {
                s["channels"]["virtual_limits"] =
                    json!([{"label": "RZ", "weights": vec![1; 12], "ceiling": 1}]);
            },
            "another virtual limit",
        ),
    ];
    for (change, words) in cases {
        let mut m = good.clone();
        change(&mut m, &mut json!({"channels": {"reference_limits": {}}}));
        write_motions(&dir, &m);
        let mut s = table_setup(&dir, &reference);
        change(&mut good.clone(), &mut s);
        let e = c.refused("mimo_random.setup", json!({"setup": s})).await;
        assert_eq!(e["reason"], "setup_invalid", "{e}");
        let r = errors(&e);
        assert!(
            r.iter()
                .any(|(k, _, m)| k == "virtual_limit_refused" && m.contains(words)),
            "{words}: {r:?}"
        );
    }

    // The file as written: RZ's weights are the rigid body's, in the file's unit.
    write_motions(&dir, &good);
    let s = table_setup(&dir, &reference);
    schema.assert_valid(&s, Some("mimoSetup"));
    let set = c.ok("mimo_random.setup", json!({"setup": s})).await;
    schema.assert_valid(&set["validation"], Some("mimoValidation"));
    let shown = &set["validation"]["virtual_limits"];
    assert_eq!(shown.as_array().unwrap().len(), 1, "{shown}");
    assert_eq!(shown[0]["label"], "RZ");
    assert_eq!(shown[0]["source"], "reference");
    assert_eq!(shown[0]["unit"], RAD);
    assert_eq!(shown[0]["abort_margin_db"], 4);
    for (k, w) in transformation()[60..].iter().enumerate() {
        assert!((shown[0]["weights"][k].as_f64().unwrap() - w).abs() < 1e-9);
    }

    // The run holds it: the controller's own settings have the row.
    c.ok("mimo_random.start", json!({})).await;
    wait_mimo(&mut c, "the review hold", |d| {
        d["phase"] == "awaiting_review" || d["state"] == "finished"
    })
    .await;
    c.ok("mimo_random.abort", json!({})).await;
    wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    let recorded = read_json(&run_folder(&root).join("setup.json"));
    assert_eq!(&recorded["resolved"]["channels"]["virtual_limits"], shown);
    let held = &recorded["resolved"]["controller"]["virtual_limits"][0];
    assert_eq!(held["label"], "RZ", "{recorded}");
    assert_eq!(held["abort_margin_db"], 4.0);
    // Changed after it was chosen: the start refuses it and nothing arms.
    c.ok("mimo_random.setup", json!({"setup": s})).await;
    let mut m = good.clone();
    m["ceilings_psd"]["RZ"][0] = json!(41);
    write_motions(&dir, &m);
    let e = c.refused("mimo_random.start", json!({})).await;
    assert!(
        e["message"].as_str().unwrap().contains("choose it again"),
        "{e}"
    );
    std::fs::remove_dir_all(&dir).ok();
}

/// The sensors of the file are the setup's control channels by name, one for one and in
/// their order. On this layout exchanging the X sensors of corners 1 and 4 leaves every
/// specified motion's weights as they were and changes only the limited one's, so the
/// weights alone cannot tell; a yaw read that way is 3.5 dB low.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sensor_that_is_not_its_control_channel_refuses_the_limited_motions() {
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, corner_table()).await;
    let dir = std::env::temp_dir().join(format!("sds-mimo-table-sensors-{}", std::process::id()));
    let reference = table_reference(&dir, 40.0);
    let good = read_json(&dir.join("table_coordinates.json"));
    type Change = fn(&mut Value);
    let cases: [(&str, Change, &[&str]); 9] = [
        (
            "two sensors exchanged whole",
            |m| m["sensors"].as_array_mut().unwrap().swap(0, 9),
            &["Corner 1 X", "Corner 4 X", "channel 1", "channel 10"],
        ),
        (
            "two sensors' places exchanged under their own names",
            |m| {
                let at = m["sensors"][0]["position"].clone();
                m["sensors"][0]["position"] = m["sensors"][9]["position"].clone();
                m["sensors"][9]["position"] = at;
            },
            &["RZ", "Corner 1 X", "Corner 4 X"],
        ),
        (
            "a sensor missing",
            |m| {
                m["sensors"].as_array_mut().unwrap().remove(3);
            },
            &["11 sensors", "channel 4", "Corner 2 X"],
        ),
        (
            "a sensor too many",
            |m| {
                let mut s = m["sensors"][0].clone();
                s["label"] = json!("Corner 5 X");
                m["sensors"].as_array_mut().unwrap().push(s);
            },
            &["13 sensors", "Corner 5 X"],
        ),
        (
            "a sensor no channel is named for",
            |m| m["sensors"][3]["label"] = json!("Corner 9 X"),
            &["Corner 9 X", "channel 4", "Corner 2 X"],
        ),
        (
            "one name twice",
            |m| m["sensors"][3]["label"] = json!("Corner 1 X"),
            &["Corner 1 X", "twice"],
        ),
        (
            "a direction that is another axis",
            |m| m["sensors"][3]["direction"] = json!([0, 1, 0]),
            &["other weights", "Corner 2 X"],
        ),
        (
            "a direction reversed",
            |m| m["sensors"][3]["direction"] = json!([-1, 0, 0]),
            &["other weights", "Corner 2 X"],
        ),
        (
            "no weights stated for the limited motion",
            |m| {
                m.as_object_mut().unwrap().remove("limited_motions");
            },
            &["limited_motions"],
        ),
    ];
    for (what, change, words) in cases {
        let mut m = good.clone();
        change(&mut m);
        write_motions(&dir, &m);
        let r = c
            .call(
                "mimo_random.setup",
                json!({"setup": table_setup(&dir, &reference)}),
            )
            .await;
        assert_eq!(r["error"]["reason"], "setup_invalid", "{what}: {r}");
        let said = errors(&r["error"]);
        assert!(
            said.iter().any(
                |(k, _, m)| k == "virtual_limit_refused" && words.iter().all(|w| m.contains(w))
            ),
            "{what}: {said:?}"
        );
    }
    // A channel with no name of its own is known by its node and direction, and one a
    // name and another a node and direction both fit is ambiguous.
    write_motions(&dir, &good);
    let mut rows = corner_table();
    rows[0]["description"] = json!("");
    rows[0]["node"] = json!(1);
    rows[0]["direction"] = json!("X+");
    set_rows(&mut c, &rows).await;
    let mut m = good.clone();
    m["sensors"][0]["label"] = json!("1X+");
    write_motions(&dir, &m);
    c.ok(
        "mimo_random.setup",
        json!({"setup": table_setup(&dir, &reference), "dry_run": true}),
    )
    .await;
    rows[1]["description"] = json!("1X+");
    set_rows(&mut c, &rows).await;
    let e = c
        .refused(
            "mimo_random.setup",
            json!({"setup": table_setup(&dir, &reference)}),
        )
        .await;
    assert!(
        errors(&e).iter().any(|(_, _, m)| m.contains("1X+")
            && m.contains("channel 1")
            && m.contains("channel 2")),
        "{e}"
    );
    std::fs::remove_dir_all(&dir).ok();
}

async fn set_rows(c: &mut Client, rows: &Value) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

fn warned(v: &Value, reason: &str) -> Vec<String> {
    v["validation"]["warnings"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|w| w["reason"] == reason)
        .map(|w| w["message"].as_str().unwrap().to_owned())
        .collect()
}

/// A limit held exactly at its ceiling reads past its margin now and then, by the scatter
/// of one loop's estimate. The setup check says how often and what would lower it, and
/// changes nothing: the margin, the frames and the setup's acceptance are the operator's.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_margin_the_estimate_scatters_past_is_warned_about_and_not_changed() {
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    // Rows 1 to 4 are controls, 5 to 12 monitors, 13 to 18 drives.
    controller(&mut c, table(4, 8, 6)).await;
    let schema = Schema::load();
    let with = |frames: u64, physical: Option<f64>, lean: Option<f64>| {
        let mut s = setup(false);
        s["channels"]["drives"] = json!((13..=18)
            .map(|d| json!({"channel": d, "ceiling_vrms": 5}))
            .collect::<Vec<_>>());
        s["estimation"]["frames_per_loop"] = json!(frames);
        if let Some(m) = physical {
            s["channels"]["limits"] = json!([{"channel": 5, "ceiling": 1, "abort_margin_db": m}]);
        }
        if let Some(m) = lean {
            s["channels"]["virtual_limits"] = json!([{"label": "Lean", "weights": [1, -1, 0, 0], "ceiling": 1,
                        "abort_margin_db": m}]);
        }
        s
    };
    const REASON: &str = "limit_trips_by_scatter";
    // Limits, and the words the warning must have: the frames and margin as set, the
    // chance on one line and for 20 lines per loop, and what brings it under 1 %.
    for (frames, physical, lean, words) in [
        (
            8,
            None,
            Some(3.0),
            &[
                "\"Lean\"",
                "8 frames",
                "3 dB",
                "1.2 %",
                "22 %",
                "34 frames",
                "5.5 dB",
            ][..],
        ),
        (16, None, Some(3.0), &["0.098 %", "2 %", "86 %"]),
        (33, None, Some(3.0), &["33 frames", "34 frames"]),
        (8, Some(3.0), None, &["channel 5", "1.2 %"]),
        (8, Some(3.0), Some(3.0), &["channel 5", "\"Lean\""]),
    ] {
        let sent = with(frames, physical, lean);
        let r = c.ok("mimo_random.setup", json!({ "setup": sent })).await;
        schema.assert_valid(&r["validation"], Some("mimoValidation"));
        assert_eq!(r["validation"]["ok"], true);
        let said = warned(&r, REASON);
        eprintln!("{said:?}");
        assert_eq!(said.len(), 1, "{frames}: {r}");
        for w in words {
            assert!(said[0].contains(w), "{w}: {}", said[0]);
        }
        // What the setup asked for is what is held.
        let loop_s = (NPTS as f64 + (frames - 1) as f64 * NPTS as f64 / 2.0) / FS;
        assert_eq!(r["state"]["grid"]["loop_s"], json!(loop_s));
        if lean.is_some() {
            assert_eq!(r["validation"]["virtual_limits"][0]["abort_margin_db"], 3);
        }
    }
    for (frames, physical, lean) in [
        (64, Some(3.0), Some(3.0)),
        (8, Some(6.0), Some(6.0)),
        // What the warnings above advise.
        (34, Some(3.0), Some(3.0)),
        (8, Some(5.5), Some(5.5)),
        (8, None, None),
    ] {
        let r = c
            .ok(
                "mimo_random.setup",
                json!({"setup": with(frames, physical, lean)}),
            )
            .await;
        assert!(warned(&r, REASON).is_empty(), "{frames}: {r}");
    }
    // Two margins, two sentences.
    let r = c
        .ok(
            "mimo_random.setup",
            json!({"setup": with(8, Some(2.0), Some(3.0))}),
        )
        .await;
    assert_eq!(warned(&r, REASON).len(), 2);
}

const UNDER: &str = "virtual_limit_under_reference";
const FAR: &str = "virtual_limit_out_of_reach";

/// The setup check says how far each virtual limit's ceiling is over the level the
/// reference itself gives the combination, cross terms and all, and warns of a limit that
/// will hold the drive down from the start and of one that cannot act.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_ceiling_is_compared_with_what_the_reference_gives_the_combination() {
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, table(4, 0, 4)).await;
    let schema = Schema::load();
    let s = setup(false);
    let r = &s["reference"];
    let per = HermitianStack::packed_len(4);
    let entry = |line: usize, a: usize, b: usize| {
        let k = line * per + HermitianStack::packed_index(4, a.min(b), a.max(b));
        let v = C64::new(r["re"][k].as_f64().unwrap(), r["im"][k].as_f64().unwrap());
        if a <= b {
            v
        } else {
            v.conj()
        }
    };
    let freqs = r["freqs_hz"].as_array().unwrap();
    let lines = freqs.len();
    // `w S w^H` on each line, summed here term by term.
    let level = |w: &[C64; 4]| -> Vec<f64> {
        (0..lines)
            .map(|line| {
                let mut p = C64::new(0.0, 0.0);
                for a in 0..4 {
                    for b in 0..4 {
                        p += w[a] * entry(line, a, b) * w[b].conj();
                    }
                }
                p.re
            })
            .collect()
    };
    let (one, i, o) = (C64::new(1.0, 0.0), C64::new(0.0, 1.0), C64::new(0.0, 0.0));
    let w = [one, -one * 0.5 + i, o, i * 2.0];
    let conjugate = level(&w.map(|x| x.conj()));
    let p = level(&w);
    let most = |p: &[f64]| p.iter().fold(0.0f64, |a, b| a.max(*b));
    let least = |p: &[f64]| p.iter().fold(f64::INFINITY, |a, b| a.min(*b));
    assert!(
        p.iter()
            .zip(&conjugate)
            .any(|(a, b)| (10.0 * (a / b).log10()).abs() > 0.5),
        "a conjugated weight would show"
    );
    let ask = |ceiling: Value, scale: f64| {
        let mut s = s.clone();
        s["channels"]["virtual_limits"] = json!([
            {"label": "Lean", "ceiling": ceiling, "abort_margin_db": 6,
             "weights": w.map(|x| x.re * scale), "weights_im": w.map(|x| x.im * scale)}]);
        s
    };
    let db = |v: &Value, k: &str| {
        v["validation"]["virtual_limits"][0][k]
            .as_f64()
            .unwrap_or_else(|| panic!("{k}: {v}"))
    };
    // A ceiling 20 dB over the highest line: the least headroom is 20 dB, and the
    // greatest that and the spread of the lines.
    let r = c
        .ok(
            "mimo_random.setup",
            json!({"setup": ask(json!(most(&p) * 100.0), 1.0)}),
        )
        .await;
    schema.assert_valid(&r["validation"], Some("mimoValidation"));
    let spread = 10.0 * (most(&p) / least(&p)).log10();
    assert!((db(&r, "headroom_low_db") - 20.0).abs() < 2e-3, "{r}");
    assert!(
        (db(&r, "headroom_high_db") - 20.0 - spread).abs() < 2e-3,
        "{spread}: {r}"
    );
    assert!(warned(&r, UNDER).is_empty() && warned(&r, FAR).is_empty());

    // 3 dB under on five lines and 10 dB over on the others.
    let points: Vec<Value> = (0..lines)
        .map(|k| {
            let by = if (100..105).contains(&k) { -3.0 } else { 10.0 };
            json!([freqs[k], p[k] * 10f64.powf(by / 10.0)])
        })
        .collect();
    let r = c
        .ok(
            "mimo_random.setup",
            json!({"setup": ask(json!(points), 1.0)}),
        )
        .await;
    let said = warned(&r, UNDER);
    assert_eq!(said.len(), 1, "{r}");
    for words in ["\"Lean\"", "3 dB", &format!("5 of {lines} lines")] {
        assert!(said[0].contains(words), "{words}: {said:?}");
    }
    let field = r["validation"]["warnings"]
        .as_array()
        .unwrap()
        .iter()
        .find(|w| w["reason"] == UNDER)
        .unwrap()["field"]
        .clone();
    assert_eq!(field, "setup.channels.virtual_limits[0]");
    assert!((db(&r, "headroom_low_db") + 3.0).abs() < 2e-3, "{r}");
    assert!((db(&r, "headroom_high_db") - 10.0).abs() < 2e-3, "{r}");

    // Out of reach is more than 30 dB over on every line, not on some.
    for (over, warns) in [(29.0, false), (31.0, true)] {
        let ceiling = json!(most(&p) * 10f64.powf(over / 10.0));
        let r = c
            .ok("mimo_random.setup", json!({"setup": ask(ceiling, 1.0)}))
            .await;
        let said = warned(&r, FAR);
        assert_eq!(said.len(), usize::from(warns), "{over}: {r}");
        assert!(warned(&r, UNDER).is_empty());
        if warns {
            assert!(
                said[0].contains("31 dB") && said[0].contains("30 dB"),
                "{said:?}"
            );
        }
    }
    // Weights of extreme size that can still be worked with: said, in numbers.
    for (scale, reason, low) in [(1e140, UNDER, -2800.0), (1e-140, FAR, 2800.0)] {
        let r = c
            .ok(
                "mimo_random.setup",
                json!({"setup": ask(json!(most(&p)), scale)}),
            )
            .await;
        schema.assert_valid(&r["validation"], Some("mimoValidation"));
        assert_eq!(warned(&r, reason).len(), 1, "{scale}: {r}");
        assert!((db(&r, "headroom_low_db") - low).abs() < 2e-3, "{r}");
    }
}

/// Under virtual control the reference says the level of a combination of the controlled
/// motions and of no other: a motion it leaves out has no headroom to state, and none is
/// made up.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_headroom_of_a_motion_the_reference_leaves_out_is_not_known() {
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, corner_table()).await;
    let dir = std::env::temp_dir().join(format!("sds-mimo-headroom-{}", std::process::id()));
    let reference = table_reference(&dir, 40.0);
    let mut s = table_setup(&dir, &reference);
    // Twice X less Y, both specified at 1e-6 with no coherence: 5e-6.
    let t = transformation();
    let both: Vec<f64> = (0..12).map(|k| 2.0 * t[k] - t[12 + k]).collect();
    s["channels"]["virtual_limits"] =
        json!([{"label": "Both", "weights": both, "ceiling": 5e-5, "abort_margin_db": 6}]);
    let r = c.ok("mimo_random.setup", json!({ "setup": s })).await;
    Schema::load().assert_valid(&r["validation"], Some("mimoValidation"));
    let l = &r["validation"]["virtual_limits"];
    assert_eq!(l[0]["label"], "Both");
    for k in ["headroom_low_db", "headroom_high_db"] {
        assert!((l[0][k].as_f64().unwrap() - 10.0).abs() < 2e-3, "{k}: {l}");
        assert_eq!(l[1]["label"], "RZ");
        assert!(
            l[1].as_object().unwrap().contains_key(k) && l[1][k].is_null(),
            "{l}"
        );
    }
    assert!(warned(&r, UNDER).is_empty() && warned(&r, FAR).is_empty());
    std::fs::remove_dir_all(&dir).ok();
}

/// A client that did not send the setup is told each limit in force: the limit channels
/// with their units, and the virtual limits with the controls their weights are for.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_client_is_told_the_limits_in_force() {
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, table(4, 8, 6)).await;
    let mut s = setup(false);
    s["channels"]["drives"] = json!((13..=18)
        .map(|d| json!({"channel": d, "ceiling_vrms": 5}))
        .collect::<Vec<_>>());
    let bare = c.ok("mimo_random.setup", json!({ "setup": s })).await;
    assert!(bare["validation"].get("limits").is_none(), "{bare}");
    assert!(bare["validation"].get("virtual_limits").is_none(), "{bare}");
    s["channels"]["limits"] = json!([{"channel": 5, "ceiling": 0.5, "abort_margin_db": 6}]);
    s["channels"]["virtual_limits"] = json!([{"label": "Lean", "weights": [1, -1, 0, 0],
        "unit": "g", "ceiling": 0.25, "abort_margin_db": 6}]);
    let set = c.ok("mimo_random.setup", json!({ "setup": s })).await;
    let mut other = Client::connect(addr).await;
    let seen = other.ok("mimo_random.validate", json!({})).await;
    assert_eq!(seen["validation"], set["validation"]);
    let v = &seen["validation"];
    Schema::load().assert_valid(v, Some("mimoValidation"));
    let rows = table(4, 8, 6);
    let name = |i: usize| rows[i]["description"].clone();
    assert_eq!(
        v["limits"],
        json!([{"channel": 5, "label": name(4), "unit": "g", "ceiling": 0.5, "abort_margin_db": 6}])
    );
    assert_eq!(
        v["virtual_limits"][0]["controls"],
        json!([name(0), name(1), name(2), name(3)])
    );
}

/// A reference whose folder carries limited motions says so at the setup check: held, or
/// left alone in this run and named, never passed over in silence.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn limited_motions_a_reference_carries_and_the_setup_does_not_hold_are_named() {
    let svc = Service::with_options(real_options());
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, corner_table()).await;
    let schema = Schema::load();
    let dir = std::env::temp_dir().join(format!("sds-mimo-table-unheld-{}", std::process::id()));
    let reference = table_reference(&dir, 40.0);
    let good = read_json(&dir.join("table_coordinates.json"));
    let held = table_setup(&dir, &reference);
    let sha = held["channels"]["reference_limits"]["sha256"].clone();
    let mut not_held = held.clone();
    not_held["channels"]["reference_limits"] = Value::Null;
    const NOT_HELD: &str = "reference_motions_not_held";
    const UNREAD: &str = "reference_motions_unread";

    let r = c
        .ok("mimo_random.setup", json!({ "setup": not_held }))
        .await;
    schema.assert_valid(&r["validation"], Some("mimoValidation"));
    let said = warned(&r, NOT_HELD);
    assert_eq!(said.len(), 1, "{r}");
    assert!(
        said[0].contains("RZ")
            && said[0].contains("carried by the reference, not held in this run"),
        "{said:?}"
    );
    let beside = &r["validation"]["reference_motions"];
    assert_eq!(beside["motions"], json!(["RZ"]));
    assert_eq!(beside["sha256"], sha);
    assert_eq!(beside["held"], false);

    let r = c.ok("mimo_random.setup", json!({ "setup": held })).await;
    schema.assert_valid(&r["validation"], Some("mimoValidation"));
    assert!(warned(&r, NOT_HELD).is_empty(), "{r}");
    assert_eq!(r["validation"]["reference_motions"]["held"], true);
    assert_eq!(r["validation"]["reference_motions"]["sha256"], sha);

    // Another reference's file, and one that is not a table's motions.
    type Change = fn(&mut Value);
    let bad: [Change; 2] = [
        |m| m["content_hash"] = json!("sha256:00"),
        |m| m["states"] = json!("none"),
    ];
    for change in bad {
        let mut m = good.clone();
        change(&mut m);
        write_motions(&dir, &m);
        let r = c
            .ok("mimo_random.setup", json!({ "setup": not_held }))
            .await;
        assert_eq!(warned(&r, UNREAD).len(), 1, "{r}");
        assert!(r["validation"]["reference_motions"].is_null());
    }
    // One that limits nothing, and none at all.
    let mut m = good.clone();
    m["states"]["RZ"] = json!("free");
    write_motions(&dir, &m);
    for _ in 0..2 {
        let r = c
            .ok("mimo_random.setup", json!({ "setup": not_held }))
            .await;
        assert!(warned(&r, UNREAD).is_empty() && warned(&r, NOT_HELD).is_empty());
        assert!(r["validation"]["reference_motions"].is_null());
        std::fs::remove_file(dir.join("table_coordinates.json")).ok();
    }
    std::fs::remove_dir_all(&dir).ok();
}

/// Reference folders the analysis side wrote (`fixtures/table_references/README.md`), a
/// synthetic plate the simulator's own standard plate answers to. Read by the reader a
/// setup uses: the weights worked out here are the ones the file states, and the run
/// holds each limited motion, which goes over its ceiling when nothing holds it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reference_folder_the_analysis_side_wrote_is_read_and_its_limits_held() {
    let schema = Schema::load();
    let from = Path::new(env!("CARGO_MANIFEST_DIR")).join("tests/fixtures/table_references");
    for (folder, limited) in [
        ("yaw_limited", &["RZ"][..]),
        ("roll_and_pitch_limited", &["RX", "RY"]),
    ] {
        let dir = from.join(folder);
        let file = read_json(&dir.join("table_coordinates.json"));
        let sensors: Vec<String> = file["sensors"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s["label"].as_str().unwrap().to_owned())
            .collect();
        let drives = ["5Z+", "6Z+", "7Z+", "8X+", "9X+", "10Y+"].map(str::to_owned);
        let place = |i: usize, role: &str, dof: &String| {
            let (node, direction) = dof.split_at(dof.len() - 2);
            support::plant_row(i as u32 + 1, role, node.parse().unwrap(), direction)
        };
        let rows: Value = sensors
            .iter()
            .enumerate()
            .map(|(k, d)| place(k, "control", d))
            .chain(
                drives
                    .iter()
                    .enumerate()
                    .map(|(k, d)| place(12 + k, "drive", d)),
            )
            .collect();
        let sha = hertzforge_reference::native::content_hash(
            &std::fs::read(dir.join("table_coordinates.json")).unwrap(),
        );
        let sha = sha.trim_start_matches("sha256:").to_owned();
        // As the shell takes it: imported, its transformation the setup's. First with the
        // motions only watched, then held.
        let mut levels = Vec::new();
        for held in [false, true] {
            let o = real_options();
            let root = o.data_root.clone();
            let addr = serve(Service::with_options(o)).await;
            let mut c = Client::connect(addr).await;
            controller(&mut c, rows.clone()).await;
            // The plate the folders were written for, on the rows named as its sensors.
            let (path, sha256) = support::write_plant(
                &root.join("plate.json"),
                "Rigid plate",
                StandardPlant::RigidPlate12x6,
                &sensors,
                &drives,
            );
            c.ok(
                "station.select",
                json!({"kind": "sim", "simulator": {"plant": {"path": path, "sha256": sha256}}}),
            )
            .await;
            let r = c
                .ok(
                    "mimo_random.reference.import",
                    json!({"path": dir.display().to_string()}),
                )
                .await;
            assert_eq!(r["ok"], true, "{r}");
            let t = &r["transforms"]["response"];
            let mut s = setup(false);
            s["channels"] = json!({
                "controls": (1..=12).map(|c| json!({"channel": c})).collect::<Vec<_>>(),
                "drives": (13..=18).map(|d| json!({"channel": d, "ceiling_vrms": 5})).collect::<Vec<_>>(),
            });
            s["space"] = json!({"kind": "virtual", "dofs": t["row_labels"],
                "response_transform": {"rows": t["rows"], "cols": t["cols"], "values": t["values"]}});
            s["reference"] = r["reference"].clone();
            s["law"] = json!({"id": "pinv_open", "params": {}});
            s["estimation"]["frames_per_loop"] = json!(64);
            s["schedule"] = json!({"mode": "auto", "levels": [{"db": 0}], "full_level_s": 600});
            if held {
                s["channels"]["reference_limits"] = json!({"sha256": sha});
            } else {
                // The same combinations, watched under a ceiling nothing reaches.
                s["channels"]["virtual_limits"] = limited
                    .iter()
                    .map(|m| {
                        json!({"label": m, "ceiling": 1e9,
                                    "weights": file["limited_motions"][m]["weights"]})
                    })
                    .collect();
            }
            let set = c.ok("mimo_random.setup", json!({ "setup": s })).await;
            schema.assert_valid(&set["validation"], Some("mimoValidation"));
            let beside = &set["validation"]["reference_motions"];
            assert_eq!(
                *beside,
                json!({"sha256": sha, "motions": limited, "held": held})
            );
            let shown = set["validation"]["virtual_limits"].as_array().unwrap();
            assert_eq!(shown.len(), limited.len());
            for (l, m) in shown.iter().zip(limited) {
                assert_eq!(l["label"], *m);
                let stated = &file["limited_motions"][m];
                if held {
                    assert_eq!(l["unit"], stated["unit"]);
                    let level = file["ceilings_psd"][m][0].as_f64().unwrap();
                    for end in ["ceiling_low", "ceiling_high"] {
                        assert!((l[end].as_f64().unwrap() / level - 1.0).abs() < 1e-9);
                    }
                }
                let w = |v: &Value| -> Vec<f64> {
                    v.as_array()
                        .unwrap()
                        .iter()
                        .map(|x| x.as_f64().unwrap())
                        .collect()
                };
                let (ours, theirs) = (w(&l["weights"]), w(&stated["weights"]));
                let size = theirs.iter().fold(0.0f64, |a, x| a.max(x.abs()));
                for (a, b) in ours.iter().zip(&theirs) {
                    assert!((a - b).abs() < 1e-9 * size, "{m}: {a} {b}");
                }
            }
            c.ok("mimo_random.start", json!({})).await;
            let at = wait_mimo(&mut c, "ten loops at full level", |d| {
                d["state"] == "finished"
                    || (d["phase"] == "full_level" && d["loop"].as_u64() >= Some(12))
            })
            .await;
            assert_ne!(at["state"], "finished", "{folder} {held}: {at}");
            c.ok("mimo_random.stop", json!({})).await;
            wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
            let run = complete_run_folder(&root);
            let d = read_json(&run.join("results/virtual_limits.json"));
            levels.push((
                array(&run, &d, "psd_last"),
                array(&run, &d, "psd_highest"),
                array(&run, &d, "loops_acted"),
            ));
        }
        let lines = file["frequencies_hz"].as_array().unwrap().len();
        let db = |a: f64, b: f64| 10.0 * (a / b).log10();
        for (i, m) in limited.iter().enumerate() {
            let ceiling = file["ceilings_psd"][m][0].as_f64().unwrap();
            let own = i * lines..(i + 1) * lines;
            let over = |v: &[f64]| -> Vec<f64> {
                v[own.clone()].iter().map(|x| db(*x, ceiling)).collect()
            };
            let mean = |v: &[f64]| v.iter().sum::<f64>() / v.len() as f64;
            let (free, held) = (mean(&over(&levels[0].0)), mean(&over(&levels[1].0)));
            let highest = over(&levels[1].1).into_iter().fold(f64::MIN, f64::max);
            let acted = levels[1].2[own].iter().filter(|x| **x > 0.0).count();
            eprintln!(
                "{folder} {m}, against its ceiling: free {free:.2} dB and held {held:.2} dB \
                 (means over the lines), highest line of any loop {highest:.2} dB, acted on \
                 {acted} of {lines} lines"
            );
            // The drives of this plate turn it in pitch hardly at all for these motions:
            // that ceiling is carried and never reached.
            if *m == "RY" {
                assert!(free < -20.0 && acted == 0, "{m}: {free} {acted}");
            } else {
                assert!(free > 1.5, "{m} is not over its ceiling when free: {free}");
                assert!(held < 0.2, "{m} is over its ceiling: {held}");
                assert_eq!(acted, lines, "{m}");
            }
            assert!(highest < 3.0, "{m}: {highest}");
        }
    }
}
