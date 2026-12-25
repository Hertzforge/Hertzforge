//! Runs that drive the LAN-XI emulator's output, through the protocol: a drive played, a
//! closed loop controlled through a resonance, and what the output does when a run is
//! ended for it. The emulator is a module played on this machine, over real sockets, and
//! every run on it is marked SIM. **No module's output has been driven.**

mod support;

use hertzforge_hal::DiscoveredDevice;
use hertzforge_playback::file::write_folder;
use hertzforge_station::lanxi_emulator::{Emulator, EmulatorParams, Fault, GeneratorParams, Wire};
use hertzforge_station::{LanxiAnswer, StationBuildError};
use sds_control::server::Service;
use sds_control::station::NiScanner;
use serde_json::{json, Value};
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};
use support::{options, serve, Client};
use tokio::sync::Mutex;

const FS: f64 = 65_536.0;
/// The highest rate, at which the least is waiting to be heard.
const RANDOM_FS: f64 = 131_072.0;
/// Every rate a run may ask for, with a block for lines 16 Hz apart.
const RATES: [(u32, u32); 4] = [
    (131_072, 8192),
    (65_536, 4096),
    (32_768, 2048),
    (16_384, 1024),
];
const LONG: Duration = Duration::from_secs(60);
/// A tick that is late by half a block ends a run, on an emulated station as on a real
/// one. So one run at a time, and [`until_on_time`].
static ONE: Mutex<()> = Mutex::const_new(());

struct LanxiOnly;

impl NiScanner for LanxiOnly {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))
    }
    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        hertzforge_station::scan_lanxi(addresses)
    }
}

/// `count` modules on one wire, each with `each` outputs on as many of its inputs, selected,
/// and a table with the controls first and then the drives.
async fn rigs(
    count: usize,
    each: u32,
    generator: GeneratorParams,
    gone_after: Duration,
) -> (Vec<Emulator>, Client, SocketAddr) {
    let wire = Wire::default();
    let on: Vec<Emulator> = (0..count)
        .map(|_| {
            Emulator::start(EmulatorParams {
                outputs: each,
                generator: Some(generator.clone()),
                wire: wire.clone(),
                ..EmulatorParams::default()
            })
            .unwrap()
        })
        .collect();
    let at: Vec<String> = on.iter().map(|e| e.addr().to_string()).collect();
    let heartbeat = Duration::from_millis(500);
    let mut o = options(LanxiOnly, 1.0, gone_after, heartbeat);
    // The controller, not the script the protocol's own tests run.
    o.mimo_driver = None;
    o.shock_engine = None;
    o.srs_engine = None;
    o.twr_engine = None;
    let svc = Service::with_options(o);
    svc.start_background();
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    let sel = c
        .ok("station.select", json!({"kind": "lanxi", "devices": at}))
        .await["selected"]
        .clone();
    assert_eq!(
        (&sel["class"], &sel["outputs"]),
        (&json!("lanxi_emulated"), &json!(count as u32 * each))
    );
    let row = |index: usize, role: &str, at: &str, channel: String| {
        json!({
            "index": index, "enabled": true, "description": format!("{role} {index}"),
            "role": role, "physical": {"device": at, "channel": channel},
            "interface": "single_ended", "iepe_bias_v": null,
            "units": if role == "drive" { "V" } else { "g" },
            "sensitivity_mv_per_eu": if role == "drive" { 1000 } else { 100 },
            "range_max": if role == "drive" { 4 } else { 100 }, "polarity": "positive",
            "control_group": null,
            "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
        })
    };
    let mut rows = Vec::new();
    for (role, kind) in [("control", "ai"), ("drive", "ao")] {
        for at in &at {
            for n in 1..=each {
                rows.push(row(rows.len() + 1, role, at, format!("{kind}{n}")));
            }
        }
    }
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let set = c
        .ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    assert_eq!(set["report"]["errors"], json!([]), "{set}");
    (on, c, addr)
}

/// One module whose output 1 is on its input 1, selected, with a control and a drive row.
async fn rig(
    resonance: Option<(f64, f64)>,
    gone_after: Duration,
) -> (Vec<Emulator>, Client, SocketAddr) {
    let generator = GeneratorParams {
        resonance,
        ..GeneratorParams::default()
    };
    rigs(1, 1, generator, gone_after).await
}

/// The output has been stopped, and is at zero.
async fn at_zero(e: &Emulator, c: &mut Client) -> Vec<f32> {
    let until = Instant::now() + Duration::from_secs(10);
    while !e.commands().iter().any(|c| c.ends_with("generator/stop")) {
        assert!(Instant::now() < until, "never told to stop");
        c.pump(Duration::from_millis(20)).await;
    }
    c.pump(Duration::from_millis(500)).await;
    let out = e.output();
    assert!(out.iter().rev().take(1000).all(|v| *v == 0.0), "still on");
    out
}

/// Run `once` until the build machine's scheduling did not end it. Each run it did end
/// has to have ended with the output at zero.
async fn until_on_time<F>(mut once: impl FnMut() -> F) -> (Vec<Emulator>, Client, Value)
where
    F: std::future::Future<Output = (Vec<Emulator>, Client, Value)>,
{
    for _ in 0..4 {
        let (e, mut c, end) = once().await;
        assert_eq!(end["source"], "SIM", "{end}");
        let why = end["end"]["message"].as_str().unwrap().to_string();
        if !why.contains("cheduling fault") && !why.contains("PeriodJitter") {
            return (e, c, end);
        }
        println!("again: {why}");
        for e in &e {
            at_zero(e, &mut c).await;
        }
    }
    panic!("this machine did not tick the loop in time once in four runs");
}

fn read(path: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap()
}

/// A burst of `seconds` whose acceleration, velocity and displacement end at zero.
fn burst(seconds: f64) -> Vec<f64> {
    let n = (seconds * FS) as usize;
    let (w, p) = (std::f64::consts::TAU * 80.0, std::f64::consts::PI / seconds);
    (0..n)
        .map(|k| {
            let t = k as f64 / FS;
            let (sn, cs) = (w * t).sin_cos();
            let a = 2.0 * p * p * (2.0 * p * t).cos() * sn + 2.0 * p * (2.0 * p * t).sin() * w * cs
                - (p * t).sin().powi(2) * w * w * sn;
            -0.5 * a / (w * w)
        })
        .collect()
}

struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Start playing `x`, written to a folder that is deleted with what is returned.
async fn play(c: &mut Client, x: &[f64]) -> Folder {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let next = NEXT.fetch_add(1, Ordering::Relaxed);
    let dir =
        Folder(std::env::temp_dir().join(format!("sds-lanxi-drive-{}-{next}", std::process::id())));
    std::fs::create_dir_all(&dir.0).unwrap();
    let mut extra = serde_json::Map::new();
    extra.insert(
        "source".into(),
        json!({"path": "made in the test", "format": "test"}),
    );
    extra.insert("tool".into(), json!("lanxi_drive"));
    let folder = dir.0.join("drive");
    let sha = write_folder(&folder, FS, &["drive 0"], x, extra).unwrap();
    let config = json!({
        "title": "Playback on LAN-XI",
        "drive": {"folder": folder.display().to_string(), "sha256": sha},
        "map": [2], "level_db": 0.0, "ceiling_v": 1.0,
        "pre_roll_s": 0.25, "post_roll_s": 0.5,
        "operator": "A. Operator", "article": "Bracket, SN 0042",
        "specification": {"document": "Test procedure", "clause": "4.2"},
    });
    let r = c.ok("playback.configure", json!({"config": config})).await;
    assert_eq!(r["check"]["pass"], true, "{}", r["check"]);
    c.ok("playback.start", json!({})).await;
    dir
}

async fn played(c: &mut Client) -> Value {
    let until = Instant::now() + LONG;
    loop {
        let s = c.ok("playback.state", json!({})).await;
        if s["state"] == "finished" {
            return s;
        }
        assert!(Instant::now() < until, "{s}");
        c.pump(Duration::from_millis(50)).await;
    }
}

/// The drive is on, as a meter would read it, or the run has ended before it was.
async fn driving(e: &Emulator, c: &mut Client) {
    let until = Instant::now() + LONG;
    while e.output().iter().all(|v| v.abs() < 0.3) {
        assert!(Instant::now() < until, "it never drove");
        if c.ok("playback.state", json!({})).await["state"] == "finished" {
            return;
        }
        c.pump(Duration::from_millis(20)).await;
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_playback_comes_out_as_it_is_in_the_file_and_is_marked_sim() {
    let _one = ONE.lock().await;
    let x = burst(0.5);
    let (e, mut c, end) = until_on_time(|| async {
        let (e, mut c, _) = rig(None, LONG).await;
        let _file = play(&mut c, &x).await;
        let end = played(&mut c).await;
        (e, c, end)
    })
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    // Every sample of the file, in order, once.
    let out = at_zero(&e[0], &mut c).await;
    let peak = |v: &[f64]| {
        (0..v.len())
            .max_by(|a, b| v[*a].abs().total_cmp(&v[*b].abs()))
            .unwrap()
    };
    let wide: Vec<f64> = out.iter().map(|v| f64::from(*v)).collect();
    let from = peak(&wide) - peak(&x);
    let off = x
        .iter()
        .zip(&wide[from..])
        .fold(0.0f64, |m, (a, b)| m.max((a - b).abs()));
    assert!(off < 1e-5, "{off} V");
    let record = PathBuf::from(end["record"]["folder"].as_str().unwrap()).join("run.json");
    let until = Instant::now() + LONG;
    while !record.exists() {
        assert!(Instant::now() < until);
        c.pump(Duration::from_millis(50)).await;
    }
    let run = read(&record);
    assert_eq!(
        (&run["source"], &run["station"]["class"]),
        (&json!("SIM"), &json!("lanxi_emulated"))
    );
}

/// The module is gone with the drive on: the run ends on a fault, never as a test that
/// finished, and the output is at zero.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_module_lost_mid_run_ends_it_on_a_fault_with_the_output_at_zero() {
    let _one = ONE.lock().await;
    let x = burst(6.0);
    for fault in [Fault::DropStream(1), Fault::DropGenerator(1)] {
        let (e, mut c, end) = until_on_time(|| async {
            let (e, mut c, _) = rig(None, LONG).await;
            let _file = play(&mut c, &x).await;
            driving(&e[0], &mut c).await;
            e[0].inject(fault);
            let end = played(&mut c).await;
            (e, c, end)
        })
        .await;
        assert_eq!(end["end"]["outcome"], "loop_faulted", "{fault:?}: {end}");
        let why = end["end"]["message"].as_str().unwrap();
        assert!(why.contains("LAN-XI"), "{fault:?}: {why}");
        at_zero(&e[0], &mut c).await;
    }
}

/// The controller is gone with the drive on: the run is stopped with its ramp.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_unattended_run_ends_with_the_safe_stop_and_the_output_at_zero() {
    let _one = ONE.lock().await;
    let x = burst(12.0);
    let (e, mut c, end) = until_on_time(|| async {
        let (e, mut c, addr) = rig(None, Duration::from_millis(1500)).await;
        let _file = play(&mut c, &x).await;
        driving(&e[0], &mut c).await;
        let mut o = Client::connect(addr).await;
        drop(c);
        let end = played(&mut o).await;
        (e, o, end)
    })
    .await;
    assert_eq!(end["end"]["outcome"], "stopped", "{end}");
    let why = end["end"]["message"].as_str().unwrap();
    assert!(why.contains("nobody held control"), "{why}");
    let out = at_zero(&e[0], &mut c).await;
    // 80 Hz at 0.5 V moves 4 mV a sample at most, and a ramp does not add a step to it.
    let step = out
        .windows(2)
        .fold(0.0f32, |m, w| m.max((w[1] - w[0]).abs()));
    assert!(step < 0.006, "a step of {step} V");
}

/// 100 to 2000 Hz, flat, at 0.6 g RMS.
fn random() -> Value {
    json!({
        "title": "Random on LAN-XI",
        "profile": {
            "breakpoints": [
                {"freq_hz": 100, "psd_g2_hz": 0.0002},
                {"freq_hz": 2000, "psd_g2_hz": 0.0002}
            ],
            "alarm_db": [3, 3], "abort_db": [6, 6]
        },
        "acquisition": {"fs_hz": RANDOM_FS, "n_pts": 8192, "n_avg": 16},
        "schedule": {"mode": "auto", "levels": [{"db": -6, "dwell_s": 1}, {"db": 0}],
                     "full_level_s": 2},
        "control": {
            "review_after_sysid": false, "drive_ceiling_vrms": 1,
            "shutdown_ramp_s": 0.75, "pretest": {"averages": 8}
        },
        "limits": [], "feasibility": null
    })
}

/// The loop closed through the output, a resonance at 400 Hz and the input.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_random_loop_holds_its_level_through_a_resonance_and_is_marked_sim() {
    let _one = ONE.lock().await;
    let (e, mut c, end) = until_on_time(|| async {
        let (e, mut c, _) = rig(Some((400.0, 0.1)), LONG).await;
        let r = c.ok("random.configure", json!({"config": random()})).await;
        assert_eq!(r["state"]["source"], "SIM", "{r}");
        c.ok("random.arm", json!({})).await;
        c.ok_when_ready("random.start", json!({}), LONG).await;
        let end = c.wait_state("finished", LONG).await;
        (e, c, end)
    })
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    at_zero(&e[0], &mut c).await;
    let record = PathBuf::from(end["record"]["folder"].as_str().unwrap()).join("end.json");
    let until = Instant::now() + LONG;
    while !record.exists() {
        assert!(Instant::now() < until);
        c.pump(Duration::from_millis(50)).await;
    }
    let judged = read(&record)["outcome"]["judged"][0].clone();
    assert_eq!(judged["judged"], 119, "{judged}");
    assert_eq!(judged["within"], 119, "{judged}");
}

/// A target the wires can reach: flat, 100 to 2000 Hz, each control's level its own and
/// neighbors partly coherent, with a phase.
fn mimo(n: usize) -> Value {
    let (mut re, mut im) = (Vec::new(), Vec::new());
    let freqs: Vec<f64> = (0..8)
        .map(|k| 100.0 + 1900.0 * f64::from(k) / 7.0)
        .collect();
    let level = |k: usize| 2e-4 * (1.0 + 0.5 * k as f64);
    for _ in 0..8 {
        for r in 0..n {
            for c in r..n {
                let between = (level(r) * level(c)).sqrt();
                let (a, b) = match c - r {
                    0 => (1.0, 0.0),
                    1 => (0.3, 0.2),
                    _ => (0.0, 0.0),
                };
                re.push(a * between);
                im.push(b * between);
            }
        }
    }
    let of = |r: std::ops::RangeInclusive<usize>, row: &dyn Fn(usize) -> Value| {
        r.map(row).collect::<Vec<_>>()
    };
    json!({
        "title": "MIMO Random on LAN-XI", "operator": "A. Operator", "article": "Bracket",
        "notes": "", "specification": {"document": "Test procedure", "clause": "4.2"},
        "channels": {
            "controls": of(1..=n, &|c| json!({"channel": c, "alarm_db": [3, 3], "abort_db": [6, 6]})),
            "drives": of(n + 1..=2 * n,
                         &|d| json!({"channel": d, "ceiling_vrms": 1, "abort_vrms": null})),
        },
        "space": {"kind": "physical"},
        "reference": {"kind": "inline", "freqs_hz": freqs, "n": n, "re": re, "im": im},
        "law": {"id": "pinv_closed", "params": {}},
        "estimation": {"fs_hz": RANDOM_FS, "n_pts": 8192, "frames_per_loop": 8,
                       "window": "hann", "overlap": 0.5, "memory_loops": 4},
        "identification": {"level_db": -6, "frames": 32, "noise_frames": 8,
                           "coherence_floor": 0.8, "condition_limit": 1000, "review": false},
        "control": {"frf": "hold", "level_ramp_s": 0, "shutdown_ramp_s": 0.5,
                    "max_loops_out": 20, "soft_start_db": 0, "law_budget": 1.0},
        "schedule": {"mode": "auto", "levels": [{"db": 0}], "full_level_s": 3},
        "backend": {"kind": "lanxi"},
    })
}

/// The loop closed on two drives of one module, each heard by both controls, and on four
/// drives of two modules.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mimo_random_loop_holds_every_control_on_one_module_and_on_two() {
    let _one = ONE.lock().await;
    for modules in [1, 2] {
        let n = 2 * modules;
        let ran = || async {
            let generator = GeneratorParams {
                cross: 0.3,
                ..GeneratorParams::default()
            };
            let (on, mut c, _) = rigs(modules, 2, generator, LONG).await;
            c.ok("mimo_random.setup", json!({ "setup": mimo(n) })).await;
            c.ok_when_ready("mimo_random.start", json!({}), LONG).await;
            let k = c
                .wait_for("the end", LONG, |e| {
                    e.topic() == "mimo_random.status" && e.data()["state"] == "finished"
                })
                .await;
            let end = c.events[k].data().clone();
            (on, c, end)
        };
        let (on, _c, end) = until_on_time(ran).await;
        assert_eq!(end["end"]["outcome"], "completed", "{end}");
        assert_eq!(end["station"]["class"], "lanxi_emulated");
        let numbers = |v: &Value| -> Vec<f64> {
            let all = v.as_array().unwrap().iter();
            all.map(|x| x.as_f64().unwrap()).collect()
        };
        let errors = numbers(&end["control_error_db"]);
        assert_eq!(errors.len(), n);
        assert!(errors.iter().all(|e| *e < 1.5), "{errors:?} dB");
        // What the outputs played, over a second at full level, is what the target
        // takes through these wires, worked out here and not by the controller.
        for (m, e) in on.iter().enumerate() {
            let level = |k: usize| 2e-4 * (1.0 + 0.5 * k as f64) * 1900.0 * 0.01;
            let (a, b) = (level(2 * m), level(2 * m + 1));
            let both = 0.3 * (a * b).sqrt();
            // The inverse of [[1, 0.3], [0.3, 1]] on each side of the target's matrix.
            let det = 1.0 - 0.3f64.powi(2);
            let want = [
                (a - 0.6 * both + 0.09 * b) / det.powi(2),
                (0.09 * a - 0.6 * both + b) / det.powi(2),
            ];
            for (number, want) in [1, 2].into_iter().zip(want) {
                let out = e.output_of(number);
                let on = out.iter().rposition(|v| *v != 0.0).unwrap();
                // Before the ramp of the stop, half a second, and what is played at the foot
                // of it: the five segments, 1.4 s, that the station is behind.
                let end = on - (RANDOM_FS * 2.3) as usize;
                let second = &out[end - RANDOM_FS as usize..end];
                let power = second.iter().map(|v| f64::from(*v).powi(2)).sum::<f64>();
                let off = 10.0 * (power / RANDOM_FS / want).log10();
                println!("{modules}, {m}/{number}: {off:.2} dB, controls {errors:?} dB");
                assert!(off.abs() < 1.0, "{modules}, {m}/{number}: {off} dB");
            }
        }
    }
}

/// Set up a test of `module`, start it, accept its identification and follow it to its end.
async fn ran(c: &mut Client, module: &str, config: Value) -> Value {
    let (key, verb, state) = match module {
        "mimo_random" => ("setup", "setup", "status"),
        _ => ("config", "configure", "state"),
    };
    c.ok(&format!("{module}.{verb}"), json!({ key: config }))
        .await;
    c.ok_when_ready(&format!("{module}.start"), json!({}), LONG)
        .await;
    let until = Instant::now() + 2 * LONG;
    loop {
        let s = c.ok(&format!("{module}.{state}"), json!({})).await;
        match s["state"].as_str().unwrap_or_default() {
            "finished" => return s,
            "awaiting_review" | "review" => {
                c.ok(&format!("{module}.proceed"), json!({})).await;
            }
            _ => {}
        }
        assert!(Instant::now() < until, "{module}: {s}");
        c.pump(Duration::from_millis(200)).await;
    }
}

/// A test of `module` on one module with `n` inputs, each wired to its own output and, when
/// there are more, faintly to the others. It completes, on an output that drove and is at
/// zero, marked SIM. What it answered at its end, and the readings sent on the way.
async fn completes(
    module: &str,
    n: u32,
    config: impl Fn(Value) -> Value,
    reference: Option<f64>,
) -> (Value, Vec<Value>) {
    let (e, mut c, end) = until_on_time(|| async {
        let generator = GeneratorParams {
            cross: if n > 1 { 0.3 } else { 0.0 },
            ..GeneratorParams::default()
        };
        let (e, mut c, _) = rigs(1, n, generator, 4 * LONG).await;
        let (_folder, sha) = match reference {
            Some(fs) => import(&mut c, module, fs, n as usize).await,
            None => (None, Value::Null),
        };
        let end = ran(&mut c, module, config(sha)).await;
        (e, c, end)
    })
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{module}: {end}");
    assert_eq!(end["source"], "SIM", "{module}: {end}");
    assert_eq!(end["station"]["class"], "lanxi_emulated", "{module}: {end}");
    let out = at_zero(&e[0], &mut c).await;
    assert!(
        out.iter().any(|v| v.abs() > 0.01),
        "{module}: it never drove"
    );
    // Between two plays it is paused, or each would be heard after a time of its own.
    let told = e[0].commands();
    let playing = told.iter().skip_while(|c| !c.ends_with("generator/start"));
    let stops = playing.filter(|c| c.ends_with("generator/stop"));
    assert_eq!(stops.count(), 1, "{module}: stopped between two plays");
    let live = c.of_topic(&format!("{module}.live"));
    let live = live.iter().map(|l| l.data().clone()).collect();
    (end, live)
}

/// A second of three tones for each control to play back, given to the service.
async fn import(c: &mut Client, module: &str, fs: f64, n: usize) -> (Option<Folder>, Value) {
    let x = |k: usize| -> Vec<f64> {
        let at = |i: usize| {
            let t = i as f64 / fs;
            let tone = |f: f64, a: f64| a * (std::f64::consts::TAU * f * t + k as f64).sin();
            (std::f64::consts::PI * t).sin().powi(2)
                * (tone(150.0, 0.4) + tone(420.0, 0.3) + tone(900.0, 0.2))
        };
        (0..fs as usize).map(at).collect()
    };
    if module == "twr" {
        let text: String = x(0).iter().map(|v| format!("{v}\n")).collect();
        let asked = json!({"text": text, "fs_hz": fs, "name": "field"});
        let r = c.ok("twr.reference.import", asked).await;
        return (None, r["reference"]["sha256"].clone());
    }
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let next = NEXT.fetch_add(1, Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!("sds-lanxi-ref-{}-{next}", std::process::id()));
    let columns: Vec<(String, Vec<f64>)> = (0..n).map(|k| (format!("c{k}"), x(k))).collect();
    let columns: Vec<(&str, &str, &[f64])> = columns
        .iter()
        .map(|(name, x)| (name.as_str(), "g", x.as_slice()))
        .collect();
    let dir = Folder(dir);
    sds_control::mimo_twr::reference::write(&dir.0, fs, &columns).unwrap();
    let asked = json!({"path": dir.0.display().to_string()});
    let r = c.ok("mimo_twr.reference.import", asked).await;
    let sha = r["reference"]["sha256"].clone();
    (Some(dir), sha)
}

/// 1 g from 20 to 2000 Hz.
fn flat() -> Value {
    json!({"label": "flat", "alarm_db": [1.5, 1.5], "abort_db": [3, 3],
           "rows": [{"freq_hz": 20, "quantity": "accel_g", "value": 1.0},
                    {"freq_hz": 2000, "quantity": "accel_g", "value": 1.0}]})
}

/// An octave, up from 100 Hz.
fn sweep(oct_per_min: f64) -> Value {
    json!({"kind": "sweep", "band_hz": [100, 200], "start_hz": 100, "direction": "up",
           "rate": {"law": "log", "oct_per_min": oct_per_min}, "end": {"sweeps": 1}})
}

fn sine(fs: f64, oct_per_min: f64) -> Value {
    json!({"title": "Sine on LAN-XI", "profile": flat(), "acquisition": {"fs_hz": fs},
           "test": sweep(oct_per_min),
           "schedule": {"mode": "auto", "levels_db": [0], "full_level": {"sweeps": 1}},
           "identification": {"review": false},
           "limits": {"drive_vpk_ceiling": 2, "drive_vpk_abort": 3}})
}

/// The largest error of a sweep's readings once it is a third of the way up.
fn worst_error(live: &[Value], of: impl Fn(&Value) -> f64) -> f64 {
    let sweeping: Vec<&Value> = live
        .iter()
        .filter(|l| l["state"] == "running" && l["frequency_hz"].as_f64() > Some(126.0))
        .collect();
    assert!(sweeping.len() > 5, "{} readings", sweeping.len());
    sweeping.into_iter().map(of).fold(0.0, f64::max)
}

/// A sweep whose response is heard a third of a second after its drive, and, at the lowest
/// rate, 1.2 s after: the level stays where it is told to. A loop that corrects again before
/// it has heard its last correction swings by decibels here.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_sine_sweep_holds_its_level_however_late_its_response_is_heard() {
    let _one = ONE.lock().await;
    for (fs, oct_per_min) in [(131_072.0, 8.0), (16_384.0, 2.0)] {
        let (end, live) = completes("sine", 1, |_| sine(fs, oct_per_min), None).await;
        let lag = end["identification"]["lag_frames"].as_f64().unwrap() / fs;
        assert!(lag > if fs > 1e5 { 0.25 } else { 1.0 }, "{lag} s at {fs}");
        let worst = worst_error(&live, |l| l["error_db"].as_f64().unwrap_or(99.0).abs());
        println!("sine at {fs}: heard {lag:.2} s late, {worst:.2} dB at worst");
        assert!(worst < 0.3, "{worst} dB at {fs}");
    }
}

/// The second control is told to lead the first by 90 degrees. A delay that is not the one
/// measured turns both by the frequency times what it is out by.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mimo_sine_sweep_holds_both_controls() {
    let _one = ONE.lock().await;
    for (fs, oct_per_min) in [(131_072, 8.0), (16_384, 2.0)] {
        let config = |_| {
            let control = |i: u32| {
                json!({"channel": i, "profile": flat(),
                       "phase": [{"freq_hz": 20, "phase_deg": 90 * (i - 1)}]})
            };
            let drive = |i: u32| json!({"channel": i, "ceiling_vpk": 2, "abort_vpk": 3});
            json!({"title": "MIMO Sine on LAN-XI",
                   "channels": {"controls": [control(1), control(2)],
                                "drives": [drive(3), drive(4)]},
                   "acquisition": {"fs_hz": fs}, "test": sweep(oct_per_min),
                   "identification": {"resolution_hz": 1, "frames": 4, "review": false},
                   "control": {"law": {"id": "matrix"}},
                   "operator": "A. Operator", "article": "Plate", "notes": ""})
        };
        let (_, live) = completes("mimo_sine", 2, config, None).await;
        let worst = |key: &'static str| {
            worst_error(&live, move |l| {
                let controls = l["controls"].as_array().unwrap().iter();
                let error = |c: &Value| c[key].as_f64().unwrap_or(999.0).abs();
                controls.map(error).fold(0.0, f64::max)
            })
        };
        let (db, deg) = (worst("error_db"), worst("phase_error_deg"));
        println!("mimo sine at {fs}: {db:.3} dB and {deg:.2} degrees at worst");
        assert!(db < 0.5 && deg < 3.0, "{db} dB and {deg} degrees at {fs}");
    }
}

/// Plays with a wait between them: each is heard as late as the one before it, or its record
/// is cut in the wrong place and it fails its judgement.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn shocks_are_played_one_after_another_and_pass() {
    let _one = ONE.lock().await;
    let spacing = json!({"cooling_s": 0.05, "settling_s": 0, "compute_s": 0});
    let limits = json!({"drive_vpk_ceiling": 3, "drive_vpk_abort": 3.5});
    let schedule = json!({"mode": "auto", "levels_db": [-6, 0], "pulses": [1, 3],
                          "advance": "on_pass", "max_pulses_per_level": 5});
    // Identified in blocks of 0.125 s, which a delay left in the response spoils first.
    for (fs, frame) in RATES {
        let shock = json!({"title": "Shock on LAN-XI",
            "pulse": {"shape": "half_sine", "amplitude_g": 5, "duration_ms": 11},
            "acquisition": {"fs_hz": fs}, "schedule": schedule, "spacing": spacing,
            "identification": {"duration_s": 2, "nfft": 2 * frame, "review": false},
            "limits": limits});
        completes("shock", 1, |_| shock.clone(), None).await;
    }
    let srs = json!({"title": "SRS on LAN-XI", "target": {"kind": "flat", "accel_g": 5},
        "bands": {"f_lo_hz": 100, "f_hi_hz": 2000, "bands_per_octave": 3, "q": 10},
        "acquisition": {"fs_hz": 65_536}, "schedule": schedule, "spacing": spacing,
        "identification": {"nfft": 16384, "review": false}, "limits": limits});
    completes("srs", 1, |_| srs.clone(), None).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mimo_shock_passes_on_both_controls() {
    let _one = ONE.lock().await;
    let config = |_| {
        let drive = |i: u32| json!({"channel": i, "ceiling_vpk": 3, "abort_vpk": 3.5});
        let pulse = |g: u32| {
            json!({"shape": "half_sine", "amplitude_g": g, "duration_ms": 3,
                   "polarity": "positive"})
        };
        json!({"title": "MIMO Shock on LAN-XI",
               "channels": {"controls": [{"channel": 1}, {"channel": 2}],
                            "drives": [drive(3), drive(4)], "limits": []},
               "target": {"kind": "waveform", "pulses": [pulse(5), pulse(4)]},
               "acquisition": {"fs_hz": 65_536, "record_len": 8192, "band_hz": [16, 2500]},
               "schedule": {"mode": "auto", "levels_db": [-6, 0]},
               "spacing": {"cooling_s": 0.2, "settling_s": 0, "compute_s": 0},
               "identification": {"drive_vrms": 0.3, "frames": 24, "review": false},
               "control": {"law": {"id": "inverse"}, "law_budget": 1}})
    };
    completes("mimo_shock", 2, config, None).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_recorded_waveform_is_replicated_on_one_drive_and_on_two() {
    let _one = ONE.lock().await;
    let fs = 65_536.0;
    let one = |sha| {
        json!({"title": "TWR on LAN-XI", "reference": {"sha256": sha},
               "identification": {"drive_vrms": 0.1, "duration_s": 2, "nfft": 4096,
                                  "review": false},
               "schedule": {"mode": "auto", "levels_db": [-6, 0]},
               "run": {"schedule": "loop", "count": 2}, "limits": {"drive_vpk_ceiling": 3}})
    };
    completes("twr", 1, one, Some(fs)).await;
    let two = |sha| {
        let control = |i: &str| json!({"channel": i, "role": "control"});
        let drive = |i: &str| json!({"channel": i, "role": "drive", "ceiling_vpk": 3});
        json!({"title": "MIMO TWR on LAN-XI", "fs_hz": fs,
               "channels": [control("1"), control("2"), drive("3"), drive("4")],
               "reference": {"sha256": sha, "columns": [{"column": "c0", "channel": "1"},
                                                        {"column": "c1", "channel": "2"}]},
               "conditioning": {"remove_mean": true, "highpass_hz": 5.0, "fix_ends": true,
                                "lead_in_s": 0.25, "lead_out_s": 0.25},
               "identification": {"max_drive_vrms": 0.5}, "ladder": {"rungs_db": [-6, 0]},
               "limits": {"max_peak_rise_db": 6.0, "first_drive_ratio": 2.0},
               "band_hz": [20, 2000], "operator": "A. Operator", "notes": ""})
    };
    completes("mimo_twr", 2, two, Some(fs)).await;
}

/// The floor and the tones on it, on one drive and on four. At 16,384 Hz the drive is heard
/// 1.3 s late.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mixed_test_holds_its_floor_and_its_tones() {
    let _one = ONE.lock().await;
    let one = |_| {
        json!({"title": "Mixed Mode on LAN-XI",
               "parts": [{"id": "floor", "kind": "floor",
                          "breakpoints": [{"freq_hz": 20, "psd_g2_hz": 0.0005},
                                          {"freq_hz": 1000, "slope_db_oct": 0}]},
                         {"id": "t1", "kind": "tone", "amplitude_g": 0.5,
                          "schedule": {"kind": "fixed", "freq_hz": 160}}],
               "acquisition": {"fs_hz": 16_384, "n_pts": 4096, "n_avg": 2, "tick_ms": 10},
               "schedule": {"mode": "auto", "levels": [{"db": -6, "dwell_s": 2}, {"db": 0}],
                            "full_level_s": 5},
               "exclusion_hz": 16,
               "control": {"pretest": {"averages": 2}, "floor_settle_s": 10, "part_ramp_s": 1,
                           "level_ramp_s": 1, "shutdown_ramp_s": 1},
               "limits": {"drive_vpk_ceiling": 3, "drive_vpk_abort": 3.5}})
    };
    let (end, _) = completes("mixed", 1, one, None).await;
    let lag = end["identification"]["lag_frames"].as_f64().unwrap();
    assert!(lag > 18_000.0, "{lag} frames");
    let four = |_| {
        let mut v = support::mmix::floor_tones_band();
        v["estimation"]["fs_hz"] = json!(131_072);
        v["estimation"]["n_pts"] = json!(32_768);
        v
    };
    completes("mimo_mixed", 4, four, None).await;
}

/// Without stopping the output between the identification and the loop.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn random_goes_from_its_identification_to_its_loop_at_every_rate() {
    let _one = ONE.lock().await;
    for (fs, points) in RATES {
        let config = |_| {
            let mut v = mimo(2);
            v["estimation"]["fs_hz"] = json!(fs);
            v["estimation"]["n_pts"] = json!(points);
            v
        };
        let (end, _) = completes("mimo_random", 2, config, None).await;
        for e in end["control_error_db"].as_array().unwrap() {
            assert!(e.as_f64().unwrap() < 1.5, "{fs}: {end}");
        }
    }
    // At the two highest, working out the identification takes longer than what the module
    // has left to play, so the output has to be paused before it.
    for (fs, points) in RATES {
        let one = |_| {
            let mut v = random();
            v["acquisition"]["fs_hz"] = json!(fs);
            v["acquisition"]["n_pts"] = json!(points);
            v
        };
        completes("random", 1, one, None).await;
    }
}
