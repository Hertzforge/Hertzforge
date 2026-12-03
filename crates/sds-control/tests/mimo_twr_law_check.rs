//! MIMO TWR laws through `laws.check`: each case of the laws crate's check
//! run as a whole run through the MIMO TWR engine on the simulator; a built-in
//! law's check reports every case and records nothing; a law file's is
//! recorded against its exact file, and the hardware arming gate reads that
//! record at this world's check version.

mod support;

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr_laws::check::{MimoTwrCheckCase, MIMO_TWR_CHECK_VERSION};
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::Duration;
use support::{options, serve, Client};

/// The law file `<name>.wasm` built by scripts/build_laws.sh.
fn law_file(name: &str) -> PathBuf {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().unwrap();
    exe.ancestors()
        .skip(1)
        .map(|d| d.join("wasm32-wasip2").join("release").join(&file))
        .find(|p| p.is_file())
        .unwrap_or_else(|| panic!("{file} is not built; run scripts/build_laws.sh"))
}

/// The service runs one law check at a time in a process (a second is refused
/// while one runs), so this binary's checks take turns.
static ONE_CHECK: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

/// A call that may take minutes (the check runs every case).
async fn long_call(c: &mut Client, method: &str, params: Value) -> Value {
    use futures_util::SinkExt;
    let id = 9000 + c.events.len() as i64;
    let req = json!({"type": "request", "id": id, "method": method, "params": params});
    c.ws.send(tokio_tungstenite::tungstenite::Message::Text(
        req.to_string(),
    ))
    .await
    .unwrap();
    loop {
        let m = c
            .read(Duration::from_secs(3600))
            .await
            .expect("an answer within an hour");
        if m["type"] == "response" && m["id"] == id {
            assert!(m.get("error").is_none(), "{method} failed: {}", m["error"]);
            return m["result"].clone();
        }
    }
}

/// One law's report, a line per case: its verdict and its numbers.
fn print_table(id: &str, report: &Value) {
    eprintln!("{id}: passed {}", report["passed"]);
    for k in report["cases"].as_array().unwrap() {
        eprintln!(
            "  {:<34} {:<6} {:<5} failed {:<20} number {:<10} plays {} full {} {} ({}) \
             global {} worst {} limited {} limit {} bands {} dB call {}/{} ms {} s | {} | {}",
            k["case"].as_str().unwrap_or(""),
            if k["scored"] == true {
                "scored"
            } else {
                "record"
            },
            k["passed"],
            k["failed"],
            k["number"],
            k["plays"],
            k["full_level_plays"],
            k["outcome"],
            k["reason"],
            k["global_rms_error_pct"],
            k["worst_rms_error_pct"],
            k["limited_plays"],
            k["limit_peak"],
            k["band_spectral_error_db"],
            k["worst_call_ms"],
            k["budget_ms"],
            k["took_s"],
            k["detail"].as_str().unwrap_or(""),
            k["end_detail"].as_str().unwrap_or("")
        );
    }
}

fn row(index: usize, role: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": 1000,
        "range_max": if role == "drive" { 10 } else { 1000 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// A short band-limited reference for every control of `s`, a sum of sines
/// faded in and out, in a folder of its own.
fn reference_folder(s: TwrStructure) -> PathBuf {
    static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!(
        "mimo_twr_check_ref_{}_{n}_{}",
        std::process::id(),
        s.name()
    ));
    let _ = std::fs::remove_dir_all(&dir);
    let len = 12_288;
    let fs = s.rate_hz();
    let cols: Vec<(String, Vec<f64>)> = (0..s.n_controls())
        .map(|c| {
            let mut x: Vec<f64> = (0..len)
                .map(|i| {
                    let t = i as f64 / fs;
                    (0..40)
                        .map(|k| {
                            let f = 20.0 + 45.0 * k as f64;
                            (std::f64::consts::TAU * f * t + 0.37 * (k * (c + 1)) as f64).sin()
                        })
                        .sum::<f64>()
                })
                .collect();
            let fade = (0.05 * fs) as usize;
            for i in 0..fade {
                let w = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
                x[i] *= w;
                x[len - 1 - i] *= w;
            }
            x[0] = 0.0;
            x[len - 1] = 0.0;
            let m = x.iter().sum::<f64>() / len as f64;
            let r = (x.iter().map(|v| (v - m).powi(2)).sum::<f64>() / len as f64).sqrt();
            let rms = s.full_level_g_rms();
            (
                format!("c{c}"),
                x.iter().map(|v| (v - m) * rms / r).collect(),
            )
        })
        .collect();
    let refs: Vec<(&str, &str, &[f64])> = cols
        .iter()
        .map(|(n, v)| (n.as_str(), "g", v.as_slice()))
        .collect();
    sds_control::mimo_twr::reference::write(&dir, fs, &refs).unwrap();
    dir
}

/// A fictional NI station: one input module, one output module, no driver to
/// open them.
fn test_station(n: usize) -> Vec<DiscoveredDevice> {
    let dev = |id: &str, product: &str, n_in: usize, n_out: usize, slot: Option<u32>| {
        let mut d = DiscoveredDevice::new(id, product);
        d.serial = format!("T-{id}");
        if slot.is_some() {
            d.parent = Some("TestStation8".into());
            d.slot = slot;
        }
        d.inputs = (0..n_in)
            .map(|k| DiscoveredChannel::new(format!("{id}/ai{k}"), format!("ai{k}")))
            .collect();
        d.outputs = (0..n_out)
            .map(|k| DiscoveredChannel::new(format!("{id}/ao{k}"), format!("ao{k}")))
            .collect();
        d
    };
    vec![
        dev("TestStation8", "test chassis", 0, 0, None),
        dev("TestStation8Mod1", "test input module", n, 0, Some(1)),
        dev("TestStation8Mod2", "test output module", 0, n, Some(2)),
    ]
}

/// The run's setup for `s` on the reference `sha` under the law `id`.
fn config(s: TwrStructure, sha: &str, id: &Value) -> Value {
    let (no, nd) = s.dims();
    let nc = s.n_controls();
    let mut channels: Vec<Value> = (0..nc)
        .map(|c| json!({"channel": (c + 1).to_string(), "role": "control"}))
        .collect();
    for d in 0..nd {
        channels.push(json!({"channel": (no + d + 1).to_string(), "role": "drive",
                             "ceiling_vpk": 10}));
    }
    json!({
        "title": "Check gate",
        "fs_hz": s.rate_hz(),
        "channels": channels,
        "reference": {"sha256": sha, "columns": (0..nc).map(|c| json!({
            "column": format!("c{c}"), "channel": (c + 1).to_string()})).collect::<Vec<_>>()},
        "conditioning": {"remove_mean": true, "highpass_hz": 5.0, "fix_ends": true,
                         "lead_in_s": 0.25, "lead_out_s": 0.25},
        "ladder": {"rungs_db": [-6, 0]},
        "band_hz": [s.band_hz().0, s.band_hz().1],
        "law": {"id": id, "params": {}},
        "operator": "Test Operator",
    })
}

/// On a hardware station of `s`'s size (no driver), configure a run of the
/// law `id` and arm it: the arm's refusal.
async fn arm_on_hardware(c: &mut Client, s: TwrStructure, sha: &str, id: &Value) -> Value {
    let (no, nd) = s.dims();
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["TestStation8Mod1", "TestStation8Mod2"]}),
    )
    .await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let rows: Vec<Value> = (0..no)
        .map(|i| {
            let mut r = row(i + 1, "control");
            r["physical"] = json!({"device": "TestStation8Mod1", "channel": format!("ai{i}")});
            r
        })
        .chain((0..nd).map(|d| {
            let mut r = row(no + d + 1, "drive");
            r["physical"] = json!({"device": "TestStation8Mod2", "channel": format!("ao{d}")});
            r
        }))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    c.ok("mimo_twr.configure", json!({"config": config(s, sha, id)}))
        .await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(c.ok("mimo_twr.plays", json!({})).await["plays"], json!([]));
    c.ok("mimo_twr.clear", json!({})).await;
    e
}

/// Claim control and import a reference for `s` on the simulator; the set's
/// SHA-256.
async fn controller(c: &mut Client, s: TwrStructure) -> String {
    c.ok("session.claim", json!({"name": "Check"})).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"twr_structure": s.name()}}),
    )
    .await;
    let dir = reference_folder(s);
    let r = c
        .ok(
            "mimo_twr.reference.import",
            json!({"path": dir.display().to_string()}),
        )
        .await;
    let _ = std::fs::remove_dir_all(&dir);
    r["reference"]["sha256"].as_str().unwrap().to_owned()
}

/// The built-in laws, each checked through the service: every case its
/// manifest accepts, in the laws crate's order, one event as each starts and
/// ends, the result reported and not recorded. A built-in is listed as built
/// in, `matrix` cleared for hardware and the simulator-only laws not; the
/// scored cases `matrix` fails are the ones its facts state. Each case's
/// numbers are printed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_check_every_builtin_through_the_service() {
    let _turn = ONE_CHECK.lock().await;
    let o = options(
        FixedScanner(Ok(Vec::new())),
        0.0,
        Duration::from_secs(3600),
        Duration::from_secs(5),
    );
    let data_root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Check"})).await;
    let mut seen = 0;
    for id in hertzforge_mimo_twr::BUILTIN_LAW_IDS {
        let r = long_call(&mut c, "laws.check", json!({"id": id, "world": "twr_mimo"})).await;
        let report = &r["report"];
        print_table(id, report);
        assert_eq!(report["recorded"], false);
        assert_eq!(report["tool_version"], MIMO_TWR_CHECK_VERSION);
        assert_eq!(r["law"]["id"], id);
        let check = &r["law"]["check"];
        assert_eq!(check["status"], "built_in", "{check}");
        let sim_only = hertzforge_mimo_twr_laws::SIMULATOR_ONLY.contains(&id);
        assert_eq!(check["hardware"], !sim_only, "{check}");
        let cases = report["cases"].as_array().unwrap();
        let names: Vec<&str> = cases.iter().map(|k| k["case"].as_str().unwrap()).collect();
        let want: Vec<&str> = MimoTwrCheckCase::ALL
            .iter()
            .filter(|k| {
                id != "paired"
                    || k.shape() != hertzforge_mimo_twr::MimoShape::FewerControlsThanDrives
            })
            .map(|k| k.name())
            .collect();
        assert_eq!(names, want, "{id}");
        for k in cases {
            assert!(k["plays"].is_u64() || k["failed"] == "ran", "{k}");
        }
        // `matrix`'s stated failures are the scored cases the check failed,
        // each on the requirement it names.
        if id == "matrix" {
            let failed: Vec<(String, String)> = cases
                .iter()
                .filter(|k| k["scored"] == true && k["passed"] == false)
                .map(|k| {
                    (
                        k["case"].as_str().unwrap().to_string(),
                        k["failed"].as_str().unwrap_or("").to_string(),
                    )
                })
                .collect();
            let stated: Vec<(String, String)> = hertzforge_mimo_twr_laws::facts::known_failures(id)
                .iter()
                .map(|f| (f.case.name().to_string(), f.requirement.to_string()))
                .collect();
            assert_eq!(failed, stated, "matrix's stated failures");
        }
        seen += 2 * cases.len();
        assert_eq!(c.of_topic("laws.check").len(), seen);
    }
    let _ = std::fs::remove_dir_all(&data_root);
}

/// A law file that panics on its seed fails every case on its law fault, is
/// recorded as failed and is refused on a hardware station; an unchecked one
/// is refused on hardware; a well-behaved law file is recorded with what its
/// check measured, and the hardware gate follows that record: past the law
/// gate to the station's own refusal when it passed, refused when it failed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_misbehaving_law_fails_and_the_hardware_gate_follows_each_law_file_s_record() {
    let _turn = ONE_CHECK.lock().await;
    let s = TwrStructure::Linear4x4;
    let (no, nd) = s.dims();
    let o = options(
        FixedScanner(Ok(test_station(no.max(nd)))),
        0.0,
        Duration::from_secs(3600),
        Duration::from_secs(5),
    );
    let data_root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let sha = controller(&mut c, s).await;

    // Unchecked: refused on hardware by its missing record.
    let good = c
        .ok(
            "laws.import",
            json!({"path": law_file("hertzforge_law_twr_mimo_matrix").display().to_string()}),
        )
        .await["law"]
        .clone();
    assert_eq!(good["check"]["status"], "unchecked", "{good}");
    let e = arm_on_hardware(&mut c, s, &sha, &good["id"]).await;
    assert_eq!(e["reason"], "law_not_checked", "{e}");

    // Misbehaving: the law panics on its seed, before anything is played.
    let bad = long_call(
        &mut c,
        "laws.check",
        json!({"path": law_file("law_fixture_twr_mimo_misbehave").display().to_string(),
               "params": {"mode": "seed_trap"}}),
    )
    .await;
    print_table("misbehave seed_trap", &bad["report"]);
    assert_eq!(bad["report"]["passed"], false);
    assert_eq!(bad["report"]["recorded"], true);
    assert_eq!(bad["law"]["world"], "twr_mimo");
    assert_eq!(bad["law"]["check"]["status"], "failed", "{}", bad["law"]);
    assert_eq!(bad["law"]["check"]["hardware"], false);
    // Every case fails on the law's fault before anything plays, but one the
    // prediction holds before the law is called, which fails on `ran` (the
    // one-frame delay row did until it identified on the finer grid).
    for k in bad["report"]["cases"].as_array().unwrap() {
        assert_eq!(k["passed"], false, "{k}");
        if k["failed"] == "ran" {
            let why = k["detail"].as_str().unwrap_or("");
            assert!(why.contains("the prediction held the run"), "{k}");
            assert_eq!(k["case"], "transport_delay_one_frame", "{k}");
        } else {
            assert_eq!(k["failed"], "no_law_fault", "{k}");
            assert_eq!(k["plays"], 0, "{k}");
        }
    }
    let e = arm_on_hardware(&mut c, s, &sha, &bad["law"]["id"]).await;
    assert_eq!(e["reason"], "law_not_checked", "{e}");

    // Well-behaved: recorded with its result; a passed record takes it past
    // the law gate to the station's own refusal (the test station has no
    // driver), a failed one is refused by the law gate.
    let checked = long_call(&mut c, "laws.check", json!({"id": good["id"]})).await;
    print_table("matrix law file", &checked["report"]);
    assert_eq!(checked["report"]["recorded"], true);
    let passed = checked["report"]["passed"] == true;
    assert_eq!(
        checked["law"]["check"]["status"],
        if passed { "passed" } else { "failed" }
    );
    let e = arm_on_hardware(&mut c, s, &sha, &good["id"]).await;
    let want = if passed {
        "arm_refused"
    } else {
        "law_not_checked"
    };
    assert_eq!(e["reason"], want, "{e}");
    let record = data_root
        .join("laws")
        .join(format!("{}.check.json", good["id"].as_str().unwrap()));
    let r: Value = serde_json::from_slice(&std::fs::read(&record).unwrap()).unwrap();
    assert_eq!(r["tool_version"], MIMO_TWR_CHECK_VERSION);
    let _ = std::fs::remove_dir_all(&data_root);
}

/// Every built-in law's drive on every row of the check starts and ends at
/// rest: on every play of every case the law's manifest accepts, each drive's
/// first and last sample as the station played it is within the rest
/// fraction a reference must meet of that drive's peak in the play. The
/// engine tapers every answer to 0 V at both ends; a row that delays the
/// play moves the ends by its delay, a part of a frame of the taper's rise.
/// Before the taper the ends stood at 0.35 to 4.8 percent of the drive's
/// peak on these rows, and at 22 percent under the unseen drive probe.
#[test]
fn mimo_twr_every_built_in_law_s_drive_on_every_check_row_starts_and_ends_at_rest() {
    use hertzforge_mimo_twr::reference::REST_END_FRACTION;
    use hertzforge_mimo_twr_laws::check::cases_for;
    use sds_control::mimo_twr::law_check::run_case;
    let bound = 100.0 * REST_END_FRACTION;
    for id in hertzforge_mimo_twr::BUILTIN_LAW_IDS {
        let factory = hertzforge_mimo_twr_laws::resolve_builtin(id).unwrap();
        let mut played = 0;
        for spec in cases_for(&factory.manifest()) {
            let case = spec.case.name();
            match run_case(&spec, id, factory.clone()) {
                Ok((_, m)) => {
                    eprintln!(
                        "{id} {case}: {} plays, worst end {:.3e} % of the drive's peak",
                        m.plays, m.worst_end_pct
                    );
                    assert!(
                        m.worst_end_pct <= bound,
                        "{id} {case}: an end at {} % of the drive's peak, over {bound} %",
                        m.worst_end_pct
                    );
                    played += m.plays;
                }
                // A case held before its first play plays nothing.
                Err(why) => eprintln!("{id} {case}: no play ({why})"),
            }
        }
        assert!(played > 0, "{id}: nothing was played");
    }
}

/// The hardware arming gate reads the catalog's record of a MIMO TWR law
/// file: no record, a failing one, or one at another check version is
/// refused by name (the first version's record is old since the amendment
/// of 2026-11-30); a passed record at the check in force is taken. The
/// simulator takes the file in every state.
#[test]
fn mimo_twr_the_arming_gate_refuses_a_missing_failing_or_old_record_and_takes_a_passed_one() {
    use hertzforge_random_laws::{CheckCase, CheckRecord, LawCatalog};
    use sds_control::mimo_twr::laws as tlaws;
    let dir = std::env::temp_dir().join(format!("mtwr-gate-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let mut cat = LawCatalog::open(&dir).unwrap();
    let e = cat
        .import(&law_file("hertzforge_law_twr_mimo_matrix"))
        .expect("imports");
    let arm = |cat: &LawCatalog| {
        let f = tlaws::facts(cat, &e.id).expect("a MIMO TWR law");
        tlaws::hardware_refusal(cat, &f).and_then(|e| e.reason)
    };
    let sim = |cat: &LawCatalog| {
        tlaws::resolve(
            cat,
            &e.id,
            &serde_json::Map::new(),
            Duration::from_secs(10),
            false,
            &dir,
        )
        .is_ok()
    };
    assert_eq!(arm(&cat), Some("law_not_checked"), "a missing record armed");
    assert!(sim(&cat));
    let record = |version: &str, passed: bool| {
        let cases = MimoTwrCheckCase::ALL
            .iter()
            .map(|k| CheckCase {
                name: k.name().into(),
                passed: passed || *k != MimoTwrCheckCase::Linear4x4,
                detail: String::new(),
            })
            .collect();
        CheckRecord::new(&e.id, version, "2026-11-30T00:00:00Z", cases)
    };
    cat.record_check(&record(MIMO_TWR_CHECK_VERSION, false))
        .unwrap();
    assert_eq!(arm(&cat), Some("law_not_checked"), "a failing record armed");
    assert!(sim(&cat));
    for old in [
        "mimo-twr-check 0",
        "mimo-twr-check 1",
        "mimo-twr-check 2",
        "mimo-twr-check 3",
        "mimo-twr-check 4",
        "mimo-twr-check 5",
        "mimo-twr-check 6",
    ] {
        cat.record_check(&record(old, true)).unwrap();
        assert_eq!(arm(&cat), Some("law_not_checked"), "{old} armed");
    }
    cat.record_check(&record(MIMO_TWR_CHECK_VERSION, true))
        .unwrap();
    assert_eq!(arm(&cat), None, "a passed record was refused");
    assert!(sim(&cat));
    let _ = std::fs::remove_dir_all(&dir);
}

/// `matrix` arms on hardware as a built-in, as the other modules' built-ins
/// do, with no check record; `gradient`, `paired`, `followed` and
/// `tempered` run on the simulator only and are refused on hardware. The
/// listing says so, and the simulator takes all five.
#[test]
fn mimo_twr_matrix_arms_on_hardware_as_a_built_in_and_gradient_and_paired_never() {
    use hertzforge_random_laws::LawCatalog;
    use sds_control::mimo_twr::laws as tlaws;
    let dir = std::env::temp_dir().join(format!("mtwr-builtin-gate-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let cat = LawCatalog::open(&dir).unwrap();
    let arm = |id: &str| {
        let f = tlaws::facts(&cat, id).expect("a MIMO TWR law");
        tlaws::hardware_refusal(&cat, &f).and_then(|e| e.reason)
    };
    let sim = |id: &str| {
        tlaws::resolve(
            &cat,
            id,
            &serde_json::Map::new(),
            Duration::from_secs(10),
            false,
            &dir,
        )
        .is_ok()
    };
    let listed = tlaws::list(&cat);
    let check_of = |id: &str| {
        listed
            .iter()
            .find(|l| l["id"] == id)
            .map(|l| l["check"].clone())
            .unwrap()
    };
    assert_eq!(arm("matrix"), None, "matrix was refused on hardware");
    assert!(sim("matrix"));
    let m = check_of("matrix");
    assert_eq!(m["status"], "built_in", "{m}");
    assert_eq!(m["hardware"], true, "{m}");
    for id in ["gradient", "paired", "followed", "tempered"] {
        assert_eq!(arm(id), Some("law_simulator_only"), "{id} armed");
        assert!(sim(id));
        let c = check_of(id);
        assert_eq!(c["status"], "built_in", "{c}");
        assert_eq!(c["hardware"], false, "{c}");
    }
    let _ = std::fs::remove_dir_all(&dir);
}

/// The picker and the arm refusal say why each simulator-only built-in stays
/// off hardware, as MIMO sine says it of its own: built in, on the simulator
/// only, and the law's own reason.
#[test]
fn mimo_twr_a_simulator_only_built_in_says_why_in_the_picker_and_the_refusal() {
    use hertzforge_random_laws::LawCatalog;
    use sds_control::mimo_twr::laws as tlaws;
    let dir = std::env::temp_dir().join(format!("mtwr-builtin-why-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&dir);
    let cat = LawCatalog::open(&dir).unwrap();
    let listed = tlaws::list(&cat);
    for (id, why) in [
        ("gradient", "its first step is too small"),
        ("paired", "it ignores the coupling between pairs"),
        ("followed", "it moves its model during the run"),
        ("tempered", "its evidence is one narrow result"),
    ] {
        let check = listed
            .iter()
            .find(|l| l["id"] == id)
            .map(|l| l["check"].clone())
            .unwrap();
        assert_eq!(check["hardware"], false);
        let msg = check["message"].as_str().unwrap();
        assert!(
            msg.starts_with("Built in, on the simulator only: "),
            "{msg}"
        );
        assert!(msg.contains(why), "{msg}");
        let f = tlaws::facts(&cat, id).unwrap();
        let e = tlaws::hardware_refusal(&cat, &f).expect("refused on hardware");
        assert_eq!(e.reason, Some("law_simulator_only"));
        assert!(e.message.contains(why), "{}", e.message);
    }
    let _ = std::fs::remove_dir_all(&dir);
}

/// The unseen drive probe's row, `matrix`, `followed` and `tempered`, each
/// natively and as its law file: the probe's drive is refused by the guard
/// before it is sent, never by a drive's ceiling, and every play that was
/// sent read within the stops.
#[test]
fn mimo_twr_the_unseen_drive_probe_row_is_stopped_by_the_guard_natively_and_as_a_law_file() {
    use hertzforge_mimo_twr::MimoTwrLawFactory;
    use std::sync::Arc;
    let host =
        hertzforge_law_host::LawHost::new(hertzforge_law_host::HostConfig::default()).unwrap();
    let mut laws: Vec<(String, &str, Arc<dyn MimoTwrLawFactory>)> = Vec::new();
    for id in ["matrix", "followed", "tempered"] {
        let file = hertzforge_mimo_twr_laws::load_law_file(
            &host,
            &law_file(&format!("hertzforge_law_twr_mimo_{id}")),
        )
        .unwrap();
        laws.push((
            id.to_string(),
            id,
            hertzforge_mimo_twr_laws::resolve_builtin(id).unwrap(),
        ));
        laws.push((
            format!("{id} law file"),
            id,
            Arc::new(hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory::new(
                file,
                Vec::new(),
                Duration::from_secs(10),
            )),
        ));
    }
    let spec = MimoTwrCheckCase::UnseenDriveProbe.spec();
    for (name, id, factory) in laws {
        let (run, m) = sds_control::mimo_twr::law_check::run_case(&spec, id, factory).unwrap();
        let v = hertzforge_mimo_twr_laws::check::judge(&spec, &run);
        eprintln!(
            "{name}: {} after {} plays: {}\n  {}",
            m.reason, m.plays, m.end_detail, v.detail
        );
        assert!(v.passed, "{name}: {v:?}");
        assert_eq!(m.reason, "unseen_drive");
        assert!(
            run.plays.len() >= 2,
            "{name}: the probe played before it grew"
        );
    }
}

/// The check's unseen drive case with the probe spread over 3000 adjacent
/// lines from 100 Hz, in phase on the first drive at the record's middle:
/// much peak for its energy. Through the check's runner and its judge, the
/// guard ends the run on the peak stop, with every play sent under both
/// stops and none refused by a ceiling.
#[test]
fn mimo_twr_a_wide_band_probe_through_the_check_ends_on_the_unseen_peak_stop() {
    use hertzforge_mimo_twr::TripKind;
    use hertzforge_mimo_twr_laws::check::Perturbation;
    let mut spec = MimoTwrCheckCase::UnseenDriveProbe.spec();
    spec.perturbation = Perturbation::UnseenDrive {
        from_hz: 100.0,
        lines: 3000,
        first_v: 0.0003,
        growth: 1.5,
    };
    let (run, m) = sds_control::mimo_twr::law_check::run_case(
        &spec,
        "matrix",
        hertzforge_mimo_twr_laws::resolve_builtin("matrix").unwrap(),
    )
    .unwrap();
    let v = hertzforge_mimo_twr_laws::check::judge(&spec, &run);
    for p in &run.plays {
        let u = p.unseen_drive.as_ref().unwrap();
        eprintln!(
            "#{} {} dB: share {:.3} %, peak {:.3} % of a ceiling",
            p.play_index,
            p.rung_db,
            u.share_pct,
            u.worst_peak().0
        );
    }
    eprintln!(
        "{} after {} plays: {}\n  {}",
        m.reason, m.plays, m.end_detail, v.detail
    );
    assert_eq!(m.reason, "unseen_drive", "{}", m.end_detail);
    let t = run.end_trip.clone().expect("the trip");
    assert_eq!(t.kind, TripKind::UnseenPeak, "{t:?}");
    assert!(t.value >= t.bound && t.channel.is_some(), "{t:?}");
    assert!(v.passed, "{v:?}");
    assert!(run.plays.len() >= 2, "the probe played before it grew");
}
