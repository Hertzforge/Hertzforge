//! A classical shock and an SRS shock run higher or lower than the spec they were given:
//! a level above 0 dB and a scale are named, a person confirms a run above the spec
//! before it arms, and the run, its state and its folder are of the scaled spec.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::ServiceOptions;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::Path;
use std::time::Duration;
use support::schema::Schema;
use support::{options, serve, Client};

/// The service on the controllers' own shock services, unpaced.
fn real() -> ServiceOptions {
    let none = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    let mut o = options(none, 0.0, Duration::from_secs(30), Duration::from_secs(5));
    o.shock_engine = None;
    o.srs_engine = None;
    o.mimo_driver = None;
    o
}

fn row(index: u32, role: &str) -> Value {
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": if role == "drive" { "V" } else { "g" }, "sensitivity_mv_per_eu": 1000,
        "range_max": 10, "polarity": "positive", "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let rows = json!([row(1, "control"), row(2, "drive")]);
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

/// Each module, the object its spec is in and the peak of it, g.
const MODULES: [(&str, &str, f64, &str); 2] = [
    ("shock", "pulse", 1.0, "g peak"),
    ("srs", "target", 2.0, "g peak SRS"),
];

fn config(module: &str, levels_db: Value) -> Value {
    let mut c = json!({
        "title": "Above the Spec",
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "auto", "levels_db": levels_db, "pulses": [1]},
        "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    });
    if module == "shock" {
        c["pulse"] = json!({"shape": "half_sine", "amplitude_g": 1, "duration_ms": 11});
        c["identification"] = json!({"duration_s": 2, "nfft": 2048, "review": false});
    } else {
        c["target"] = json!({"kind": "breakpoints", "points": [[50, 1], [500, 2], [3000, 2]]});
        c["bands"] = json!({"f_lo_hz": 100, "f_hi_hz": 2000});
        c["identification"] = json!({"nfft": 4096, "review": false});
    }
    c
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_level_above_the_spec_is_warned_of_and_arms_once_a_person_confirms_it() {
    let schema = Schema::load();
    for (module, _, peak, of) in MODULES {
        let addr = serve(sds_control::server::Service::with_options(real())).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let m = |verb: &str| format!("{module}.{verb}");
        // At the spec: nothing to confirm.
        let at_spec = json!({"config": config(module, json!([-6, 0]))});
        let r = c.ok(&m("configure"), at_spec).await;
        assert!(r["derived"].get("above_spec").is_none(), "{r}");

        let over = json!({"config": config(module, json!([-6, 0, 3]))});
        let r = c.ok(&m("configure"), over).await;
        schema.assert_valid(&r, Some(&format!("{module}ConfigureResult")));
        let above = r["derived"]["above_spec"].clone();
        let to = above["peak_g"].as_f64().unwrap();
        assert!((to / peak - 10f64.powf(0.15)).abs() < 1e-3, "{above}");
        assert_eq!(above["question"], "Did you mean -3 dB?");
        let warned: Vec<_> = r["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .filter(|w| w["reason"] == "level_above_spec")
            .collect();
        assert_eq!(warned.len(), 1, "{r}");
        assert_eq!(warned[0]["field"], "schedule.levels_db[2]");
        let said = warned[0]["message"].as_str().unwrap();
        assert!(said.contains(&format!("{to} {of}, where")), "{said}");

        // Neither arm nor start goes on until it is confirmed, and nothing changes state.
        for verb in ["arm", "start"] {
            let e = c.refused(&m(verb), json!({})).await;
            assert_eq!(
                e["reason"], "above_spec_unconfirmed",
                "{module} {verb}: {e}"
            );
            assert_eq!(e["detail"]["above_spec"], above);
        }
        let e = c
            .refused(&m("arm"), json!({"above_spec_confirmed": "yes"}))
            .await;
        assert_eq!(e["detail"]["param"], "above_spec_confirmed", "{e}");
        assert_eq!(c.ok(&m("state"), json!({})).await["state"], "configured");
        let s = c.ok(&m("arm"), json!({"above_spec_confirmed": true})).await;
        assert_eq!(s["state"], "armed", "{s}");
        let log = c.ok(&m("log"), json!({})).await;
        let said: Vec<_> = log["entries"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|e| e["text"].as_str())
            .filter(|t| t.starts_with("confirmed by "))
            .collect();
        assert_eq!(said.len(), 1, "{log}");
        assert!(said[0].contains(&format!("{to} {of}")), "{log}");

        // A new run of the same setup asks again.
        c.ok(&m("stop"), json!({})).await;
        c.ok(&m("reset"), json!({})).await;
        let e = c.refused(&m("start"), json!({})).await;
        assert_eq!(e["reason"], "above_spec_unconfirmed", "{e}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_scaled_spec_is_what_runs_and_the_spec_as_sent_is_kept() {
    let schema = Schema::load();
    for (module, part, peak, of) in MODULES {
        let o = real();
        let addr = serve(sds_control::server::Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let m = |verb: &str| format!("{module}.{verb}");
        let mut cfg = config(module, json!([0]));
        cfg[part]["scale"] = json!({"by": "peak_g", "value": 2});
        let r = c.ok(&m("configure"), json!({"config": cfg.clone()})).await;
        schema.assert_valid(&r, Some(&format!("{module}ConfigureResult")));
        let said = format!(
            "Scaled 2x on peak g (+6.02 dB): {} {of}, where the test spec is {peak} {of}.",
            2.0 * peak
        );
        assert_eq!(r["derived"]["scale"]["message"], said, "{r}");
        assert_eq!(r["state"]["spec_scale_db"], 6.021, "{r}");
        assert_eq!(c.ok(&m("config"), json!({})).await["config"], cfg);

        let e = c.refused(&m("start"), json!({})).await;
        assert_eq!(e["reason"], "above_spec_unconfirmed", "{e}");
        c.ok(&m("arm"), json!({"above_spec_confirmed": true})).await;
        c.ok(&m("start"), json!({})).await;
        let i = c
            .wait_for("the run's end", Duration::from_secs(120), |e| {
                e.topic() == m("state") && e.data()["state"] == "finished"
            })
            .await;
        let end = c.events[i].data().clone();
        schema.assert_valid(&end, Some(&format!("{module}State")));
        assert_eq!(end["end"]["outcome"], "completed", "{end}");
        let folder = end["record"]["folder"].as_str().unwrap();
        let setup = std::fs::read_to_string(Path::new(folder).join("setup.json")).unwrap();
        let setup: Value = serde_json::from_str(&setup).unwrap();
        assert_eq!(setup["derived"]["scale"]["message"], said);
        assert_eq!(setup["config"], cfg, "the spec as sent is kept");
        // The pulse the schedule fired is of the scaled spec, and so is its target.
        let resolved = &setup["resolved"];
        if module == "shock" {
            assert_eq!(resolved["pulse"]["amplitude_g"], 2);
            let got = end["last_pulse"]["peak_g"].as_f64().unwrap();
            assert!((got / 2.0 - 1.0).abs() < 0.15, "{end}");
        } else {
            assert_eq!(resolved["target"]["points"][1], json!([500, 4]));
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_preview_is_of_the_scaled_spec() {
    let addr = serve(sds_control::server::Service::with_options(real())).await;
    let mut c = Client::connect(addr).await;
    let mut peaks = Vec::new();
    for scale in [json!(null), json!({"by": "db", "value": -20})] {
        let mut srs = json!({"target": {"kind": "flat", "accel_g": 50},
                             "bands": {"f_lo_hz": 100, "f_hi_hz": 2000}, "fs_hz": 20480});
        srs["target"]["scale"] = scale.clone();
        let pulse = json!({"pulse": {"shape": "half_sine", "amplitude_g": 20, "duration_ms": 11,
                                     "scale": scale}});
        peaks.push((
            c.ok("shock.preview", pulse).await["derived"]["reference"]["peak_g"]
                .as_f64()
                .unwrap(),
            c.ok("srs.preview", srs).await["derived"]["target_g"][0]
                .as_f64()
                .unwrap(),
        ));
    }
    let (sent, scaled) = (peaks[0], peaks[1]);
    assert!((sent.0 / scaled.0 - 10.0).abs() < 0.01, "{peaks:?}");
    assert!((sent.1 / scaled.1 - 10.0).abs() < 0.01, "{peaks:?}");
    for (method, params) in [
        (
            "shock.preview",
            json!({"pulse": {"shape": "half_sine", "amplitude_g": 20, "duration_ms": 11,
                             "scale": {"by": "db", "value": 13}}}),
        ),
        (
            "srs.preview",
            json!({"target": {"kind": "flat", "accel_g": 50, "scale": {"by": "db", "value": 13}},
                   "bands": {"f_lo_hz": 100, "f_hi_hz": 2000}}),
        ),
    ] {
        let e = c.refused(method, params).await;
        assert_eq!(e["reason"], "bad_params", "{method}: {e}");
    }
}
