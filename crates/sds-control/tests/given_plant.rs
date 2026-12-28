//! A plant given to the simulator as a file (`docs/plant-file.md`), over the wire:
//! `station.select` reads and states it, MIMO Random and Random play it on the
//! channel table's rows, a table it cannot place is refused by row, and a run's
//! record names it.

mod support;

use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_sdm::{HermitianStack, C64};
use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::Duration;
use support::schema::Schema;
use support::{msine, options, plant_file, plant_row, serve, sim_config, Client};

const LONG: Duration = Duration::from_secs(600);
const FS: f64 = 4096.0;
const NPTS: usize = 2048;
const BAND: (f64, f64) = (160.0, 1500.0);

/// The service with the real MIMO driver and the simulator unpaced.
fn opts() -> ServiceOptions {
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(600),
        Duration::from_secs(5),
    );
    o.mimo_driver = None;
    o
}

/// A folder of this test's own under the system's temporary one.
fn folder(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!("sds-given-plant-{}-{name}", std::process::id()))
}

async fn claim(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
}

async fn select_plant(c: &mut Client, path: &str, sha256: &str) -> Value {
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"plant": {"path": path, "sha256": sha256}}}),
    )
    .await
}

async fn set_table(c: &mut Client, rows: Vec<Value>) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

/// The plant's outputs and drives the MIMO table below holds, as indices into the
/// file's own rows: three of its four outputs and three of its four drives, neither
/// in the file's order. No standard plant is 3 by 3.
const OUTPUTS: [usize; 3] = [3, 1, 0];
const DRIVES: [usize; 3] = [2, 0, 3];

/// Controls 1 to 3 at the file's outputs [`OUTPUTS`] and drives 4 to 6 at its drives
/// [`DRIVES`]: the file names its outputs `1X+` to `4X+` and its drives `5Z+` to `8Z+`.
fn three_by_three() -> Vec<Value> {
    let mut rows: Vec<Value> = OUTPUTS
        .iter()
        .enumerate()
        .map(|(k, o)| plant_row(k as u32 + 1, "control", *o as u32 + 1, "X+"))
        .collect();
    rows.extend(
        DRIVES
            .iter()
            .enumerate()
            .map(|(k, d)| plant_row(k as u32 + 4, "drive", *d as u32 + 5, "Z+")),
    );
    rows
}

/// A deterministic generator for the drive's mixing matrix.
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

/// Each drive's share of the reference's drive: unequal, so that the drives found for
/// the reference tell the table's drives apart.
const WEIGHTS: [f64; 3] = [1.0, 0.5, 0.25];

/// A reference the plant reaches on the rows of [`three_by_three`], and the rms each
/// drive plays to reach it, V: `H X H^H` with the plant's exact FRF from the table's
/// drives to its controls and a partially coherent drive of about `vrms` times its
/// weight a drive. On any other choice or order of the plant's rows the same
/// reference needs other drives.
fn reachable_reference(vrms: f64) -> (Value, Vec<f64>) {
    let plant = StandardPlant::Modal4x4.build();
    let df = FS / NPTS as f64;
    let lines = NPTS / 2 + 1;
    let h = plant.model.analytic_frf(lines, df, FS);
    let (lo, hi) = (
        (BAND.0 / df).round() as usize,
        (BAND.1 / df).round() as usize + 1,
    );
    let bw = (hi - lo) as f64 * df;
    let n = 3;
    let mut rng = Rng(0xD21E ^ 0x9E37_79B9_7F4A_7C15);
    let a: Vec<C64> = (0..n * n).map(|_| C64::new(rng.sym(), rng.sym())).collect();
    let psd = vrms * vrms / bw;
    let x = |i: usize, j: usize| {
        let mut s = C64::new(0.0, 0.0);
        for k in 0..n {
            s += a[i * n + k] * a[j * n + k].conj();
        }
        let mut v = s * (0.4 / n as f64);
        if i == j {
            v += C64::new(0.6, 0.0);
        }
        v * psd * WEIGHTS[i] * WEIGHTS[j]
    };
    let (mut freqs, mut re, mut im) = (Vec::new(), Vec::new(), Vec::new());
    for line in lo..hi {
        freqs.push(line as f64 * df);
        for (r, &out_r) in OUTPUTS.iter().enumerate() {
            for (c, &out_c) in OUTPUTS.iter().enumerate().skip(r) {
                let mut acc = C64::new(0.0, 0.0);
                for (p, &drive_p) in DRIVES.iter().enumerate() {
                    for (q, &drive_q) in DRIVES.iter().enumerate() {
                        acc += h.get(line, out_r, drive_p)
                            * x(p, q)
                            * h.get(line, out_c, drive_q).conj();
                    }
                }
                re.push(acc.re);
                im.push(if r == c { 0.0 } else { acc.im });
            }
        }
    }
    assert_eq!(re.len(), freqs.len() * HermitianStack::packed_len(n));
    let drives = (0..n).map(|i| (x(i, i).re * bw).sqrt()).collect();
    (
        json!({"kind": "inline", "freqs_hz": freqs, "n": n, "re": re, "im": im}),
        drives,
    )
}

fn mimo_setup(reference: Value) -> Value {
    let mut s = json!({
        "title": "Three-Axis Random on a Plant File",
        "channels": {
            "controls": (1..=3).map(|c| json!({"channel": c, "alarm_db": [3, 3], "abort_db": [6, 6]})).collect::<Vec<_>>(),
            "drives": (4..=6).map(|d| json!({"channel": d, "ceiling_vrms": 5, "abort_vrms": null})).collect::<Vec<_>>(),
        },
        "space": {"kind": "physical"},
        "reference": reference,
        "law": {"id": "pinv_closed", "params": {}},
        "estimation": {"fs_hz": FS, "n_pts": NPTS, "frames_per_loop": 16, "window": "hann",
                        "overlap": 0.5, "memory_loops": 4},
        "identification": {"level_db": -20, "frames": 64, "noise_frames": 16,
                           "coherence_floor": 0.5, "condition_limit": 1000, "review": true},
        "control": {"frf": "hold", "level_ramp_s": 0, "shutdown_ramp_s": 2, "max_loops_out": 5},
        "schedule": {"mode": "auto", "levels": [{"db": 0}], "full_level_s": 600.0},
        "backend": {"kind": "sim"},
    });
    // A debug build of the linear algebra is many times slower than release: the
    // law gets the whole loop, as in the service's own MIMO wire tests.
    if cfg!(debug_assertions) {
        s["control"]["law_budget"] = json!(1.0);
    }
    s
}

async fn wait_mimo(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| {
            e.topic() == "mimo_random.status" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn station_select_reads_a_plant_file_and_states_it() {
    let schema = Schema::load();
    let dir = folder("select");
    let (path, sha256) = plant_file(&dir);
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    claim(&mut c).await;

    let r = select_plant(&mut c, &path, &sha256).await;
    schema.assert_valid(&r, Some("stationSelectResult"));
    let plant = &r["selected"]["simulator"]["plant"];
    assert_eq!(plant["name"], "Four by four", "{r}");
    assert_eq!(plant["kind"], "modal");
    assert_eq!(plant["path"], path.as_str());
    assert_eq!(plant["sha256"], sha256.as_str());
    assert_eq!(
        plant["outputs"][3],
        json!({"dof": "4X+", "quantity": "acceleration", "unit": "g"})
    );
    assert_eq!(
        plant["drives"],
        json!([{"dof": "5Z+", "quantity": "", "unit": "V"}, {"dof": "6Z+", "quantity": "", "unit": "V"},
               {"dof": "7Z+", "quantity": "", "unit": "V"}, {"dof": "8Z+", "quantity": "", "unit": "V"}])
    );
    // The station's list states the selection the same way.
    let list = c.ok("station.list", json!({})).await;
    schema.assert_valid(&list, Some("stationList"));
    assert_eq!(
        list["selected"]["simulator"]["plant"]["sha256"],
        sha256.as_str()
    );

    // Selecting the simulator without a plant lets it go, and names none.
    let r = c.ok("station.select", json!({"kind": "sim"})).await;
    assert_eq!(
        r["selected"]["simulator"],
        json!({"shock_plant": null, "sine_structure": null})
    );

    // A plant that is not the file named, is not found, is named by a relative
    // path, is given with a named model, or is given with NI, is refused.
    let refused = [
        (
            json!({"plant": {"path": path, "sha256": "00ff"}}),
            "simulator.plant",
            "not 00ff",
        ),
        (
            json!({"plant": {"path": dir.join("none.json"), "sha256": sha256}}),
            "simulator.plant",
            "could not be read",
        ),
        (
            json!({"plant": {"path": "four-by-four.json", "sha256": sha256}}),
            "simulator.plant",
            "full path",
        ),
        (
            json!({"plant": {"path": path}}),
            "simulator.plant",
            "\"sha256\"",
        ),
        (
            json!({"plant": {"path": path, "sha256": sha256}, "sine_structure": "sine-weak-4x4"}),
            "simulator.plant",
            "not both",
        ),
    ];
    for (simulator, param, words) in refused {
        // One of these leaves a required member out on purpose.
        let id = c
            .send_off_description(
                "station.select",
                json!({"kind": "sim", "simulator": simulator}),
            )
            .await;
        let e = c.answer(id, LONG).await.unwrap()["error"].clone();
        assert_eq!(e["reason"], "bad_params", "{simulator}: {e}");
        assert_eq!(e["detail"]["param"], param, "{simulator}: {e}");
        assert!(
            e["message"].as_str().unwrap().contains(words),
            "{simulator}: {e}"
        );
    }
    // A refused selection changes nothing.
    let list = c.ok("station.list", json!({})).await;
    assert!(
        list["selected"]["simulator"].get("plant").is_none(),
        "{list}"
    );
    std::fs::remove_dir_all(&dir).ok();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_random_plays_the_given_plant_on_the_tables_rows() {
    let dir = folder("mimo");
    let (path, sha256) = plant_file(&dir);
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    claim(&mut c).await;
    select_plant(&mut c, &path, &sha256).await;
    set_table(&mut c, three_by_three()).await;
    let (reference, drive_rms) = reachable_reference(0.5);
    let set = c
        .ok("mimo_random.setup", json!({"setup": mimo_setup(reference)}))
        .await;
    assert_eq!(set["validation"]["ok"], true, "{set}");
    c.ok("mimo_random.start", json!({})).await;

    // The prediction at the review hold is made on the FRF identified on the station:
    // the drives it finds for this reference are the ones the plant's rows at the
    // table's places need, row for row.
    let review = wait_mimo(&mut c, "the review hold", |d| {
        d["phase"] == "awaiting_review"
    })
    .await;
    assert_eq!(review["gates"]["passed"], true, "{review}");
    let predicted: Vec<f64> = review["prediction"]["drive_rms_v"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_f64().unwrap())
        .collect();
    assert_eq!(predicted.len(), 3);
    for (k, (got, want)) in predicted.iter().zip(&drive_rms).enumerate() {
        assert!(
            (got / want - 1.0).abs() < 0.05,
            "drive {k} is predicted at {got} V rms, and the plant's rows need {want}: \
             {predicted:?} against {drive_rms:?}"
        );
    }
    // The drives differ enough that another order of them would not pass.
    assert!(
        drive_rms[0] > 1.5 * drive_rms[1] && drive_rms[1] > 1.5 * drive_rms[2],
        "{drive_rms:?}"
    );

    c.ok("mimo_random.proceed", json!({})).await;
    let full = wait_mimo(&mut c, "full level", |d| d["phase"] == "full_level").await;
    assert_eq!(full["control_error_db"].as_array().unwrap().len(), 3);
    c.ok("mimo_random.stop", json!({})).await;
    let done = wait_mimo(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(done["end"]["outcome"], "operator_stop", "{done}");

    // The record names the plant, and the station it was played on.
    let run = msine::complete(&msine::folder(&done)).await;
    assert_eq!(run["source"], "SIM", "{run}");
    let sim = &run["sim"];
    assert_eq!(sim["model"], "plant_file", "{sim}");
    assert_eq!(
        sim["plant"],
        json!({"name": "Four by four", "kind": "modal", "sha256": sha256})
    );
    assert_eq!(sim["parameters"]["inputs"], 3);
    assert_eq!(sim["parameters"]["outputs"], 3);
    assert_eq!(sim["parameters"]["sample_rate_hz"], FS);
    assert!(sim["parameters"]["modes"].as_u64().unwrap() >= 4, "{sim}");
    assert!(sim["parameters"].get("resonances").is_none(), "{sim}");
    std::fs::remove_dir_all(&dir).ok();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_table_the_plant_cannot_place_is_refused_by_row() {
    let dir = folder("rows");
    let (path, sha256) = plant_file(&dir);
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    claim(&mut c).await;
    select_plant(&mut c, &path, &sha256).await;
    // Control 2 is at a place the plant has no output, and drive 6 has no node.
    let mut rows = three_by_three();
    rows[1] = plant_row(2, "control", 9, "X+");
    rows[5].as_object_mut().unwrap().remove("node");
    set_table(&mut c, rows).await;

    let (reference, _) = reachable_reference(0.5);
    let e = c
        .refused("mimo_random.setup", json!({"setup": mimo_setup(reference)}))
        .await;
    assert_eq!(e["reason"], "setup_invalid", "{e}");
    let items: Vec<&Value> = e["detail"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|i| i["reason"] == "plant_unknown")
        .collect();
    assert_eq!(items.len(), 1, "{e}");
    let words = items[0]["message"].as_str().unwrap();
    assert!(
        words.contains("the simulator's structure \"Four by four\"")
            && words.contains("row 2 is at 9X+, and the structure has no output there")
            && words.contains("row 6 has no node and direction"),
        "{words}"
    );

    // Random says the same of its own table when it is configured.
    let e = c
        .refused(
            "random.configure",
            json!({"config": sim_config("auto", json!([{"db": 0}]), 1.0)}),
        )
        .await;
    let words = e.to_string();
    assert!(
        words.contains("plant_unknown") && words.contains("row 2 is at 9X+"),
        "{e}"
    );
    std::fs::remove_dir_all(&dir).ok();
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn random_plays_the_given_plant_and_its_record_names_it() {
    let dir = folder("random");
    let (path, sha256) = plant_file(&dir);
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    claim(&mut c).await;
    select_plant(&mut c, &path, &sha256).await;
    // One drive of the plant's four, a control and a monitor: the other drives are
    // not driven.
    set_table(
        &mut c,
        vec![
            plant_row(1, "control", 2, "X+"),
            plant_row(2, "monitor", 4, "X+"),
            plant_row(3, "drive", 6, "Z+"),
        ],
    )
    .await;
    c.ok(
        "random.configure",
        json!({"config": sim_config("auto", json!([{"db": -6, "dwell_s": 1}, {"db": 0}]), 1.0)}),
    )
    .await;
    c.ok("random.start", json!({})).await;
    let end = c.wait_state("finished", LONG).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let run = msine::complete(&msine::folder(&end)).await;
    assert_eq!(run["source"], "SIM", "{run}");
    let sim = &run["sim"];
    assert_eq!(sim["model"], "plant_file", "{sim}");
    assert_eq!(sim["plant"]["sha256"], sha256.as_str());
    assert_eq!(sim["parameters"]["inputs"], 2);
    assert_eq!(sim["parameters"]["outputs"], 1);
    std::fs::remove_dir_all(&dir).ok();
}
