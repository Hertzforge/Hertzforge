//! The ceiling a person types for an article, on the simulator standing in for hardware
//! behind the gate ([`Service::stand_in_for`], which only this crate's unit tests have).

use super::ceiling::{self, For, Given, Typed};
use super::run_tests::{closed, configuration, plant, table};
use crate::agent_client::AgentClient;
use crate::protocol::MethodError;
use crate::seat::Level;
use crate::server::{Conn, Service, ServiceOptions};
use crate::station::FixedScanner;
use crate::stored_model::Signed;
use hertzforge_module_abi::StationClass;
use hertzforge_station::StationBuildError;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::{Duration, Instant};

const HARDWARE: [StationClass; 6] = [
    StationClass::NiReal,
    StationClass::NiSimulated,
    StationClass::Dt9837Real,
    StationClass::Dt9837Emulated,
    StationClass::LanxiReal,
    StationClass::LanxiEmulated,
];

struct Desk {
    svc: Arc<Service>,
    person: Conn,
    dir: PathBuf,
}

impl Drop for Desk {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

impl Desk {
    /// A person in control of the simulator, which stands in for `class`, with the run
    /// configured.
    async fn new(name: &str, class: Option<StationClass>) -> Desk {
        let dir = std::env::temp_dir().join(format!("sds-ceiling-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let text = plant().to_string();
        std::fs::write(dir.join("plant.json"), &text).unwrap();
        let sha: String = (Sha256::digest(text.as_bytes()).iter())
            .map(|b| format!("{b:02x}"))
            .collect();
        let scan = FixedScanner(Err(StationBuildError::NiDriverUnavailable("none".into())));
        let mut o = ServiceOptions {
            scanner: Arc::new(scan),
            data_root: dir.clone(),
            sim_speed: 0.0,
            timeout: Duration::from_secs(600),
            heartbeat: Duration::from_secs(600),
            ..ServiceOptions::default()
        };
        o.record.stream_buffer_s = 600.0;
        let person = Conn {
            id: 1,
            peer: "test".into(),
            agent: None,
        };
        let d = Desk {
            svc: Service::with_options(o),
            person,
            dir,
        };
        d.ok("session.claim", json!({"name": "Shell"})).await;
        let path = d.dir.join("plant.json").display().to_string();
        d.ok(
            "station.select",
            json!({"kind": "sim", "simulator": {"plant": {"path": path, "sha256": sha}}}),
        )
        .await;
        let rev = d.ok("channels.get", json!({})).await["revision"].clone();
        let rows: Vec<Value> = (table().channels.iter())
            .map(crate::table::row_json)
            .collect();
        d.ok("channels.set", json!({"revision": rev, "channels": rows}))
            .await;
        if let Some(class) = class {
            d.svc.stand_in_for(class).await;
        }
        d.configure().await;
        d
    }

    async fn call(&self, method: &str, params: Value) -> Result<Value, MethodError> {
        let params = params.as_object().unwrap();
        let r = self.svc.call(&self.person, method, params).await;
        r.map(|(v, _)| v)
    }

    async fn ok(&self, method: &str, params: Value) -> Value {
        let r = self.call(method, params).await;
        r.unwrap_or_else(|e| panic!("{method}: {e:?}"))
    }

    async fn refused(&self, method: &str, params: Value) -> &'static str {
        match self.call(method, params).await {
            Ok(v) => panic!("{method} was not refused: {v}"),
            Err(e) => {
                // A person reads it: it names no method of the protocol.
                assert!(!e.message.contains("model_finder."), "{}", e.message);
                e.reason.unwrap_or("none")
            }
        }
    }

    async fn configure(&self) -> Value {
        let config = json!({"config": configuration()});
        self.ok("model_finder.configure", config).await["state"].clone()
    }

    async fn until(&self, state: &str) -> Value {
        let end = Instant::now() + Duration::from_secs(120);
        loop {
            let v = self.ok("model_finder.status", json!({})).await;
            if v["state"] == state {
                return v;
            }
            assert!(Instant::now() < end, "waiting for {state}: {v:#}");
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
    }
}

fn typed(percent: f64) -> Value {
    json!({"ceiling_percent": percent, "reason": "The ceiling for this article",
           "operator": "A. Person"})
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn no_hardware_station_is_armed_without_a_ceiling_a_person_typed() {
    for class in HARDWARE {
        let d = Desk::new(&format!("arm-{class:?}"), Some(class)).await;
        let s = d.ok("model_finder.status", json!({})).await;
        assert_eq!(s["ceiling"]["needed"], true, "{class:?}");
        assert!(s["ceiling"].get("typed").is_none());
        let arm = d.refused("model_finder.arm", json!({})).await;
        assert_eq!(arm, "ceiling_not_typed", "{class:?}");
        // One nobody put a name to does not count, and a blank name is no name.
        let unnamed = json!({"ceiling_percent": 50, "reason": "Lower"});
        d.ok("model_finder.set_ceiling", unnamed).await;
        let arm = d.refused("model_finder.arm", json!({})).await;
        assert_eq!(arm, "ceiling_not_typed", "{class:?}");
        let blank = json!({"ceiling_percent": 50, "reason": "Lower", "operator": " "});
        let r = d.refused("model_finder.set_ceiling", blank).await;
        assert_eq!(r, "no_name");
        d.ok("model_finder.set_ceiling", typed(50.0)).await;
        // Another run needs it typed again.
        let s = d.configure().await;
        assert!(s["ceiling"].get("typed").is_none(), "{s}");
        let arm = d.refused("model_finder.arm", json!({})).await;
        assert_eq!(arm, "ceiling_not_typed", "{class:?}");
        let s = d.ok("model_finder.set_ceiling", typed(50.0)).await["state"].clone();
        let given = &s["ceiling"]["typed"]["given"][0];
        assert_eq!(given["by"], "A. Person");
        assert_eq!(given["seat"], "Shell (controller)");
        assert_eq!(given["percent"], 50);
        assert_eq!(s["ceiling"]["typed"]["for"]["design"], "Bracket");
        let s = d.ok("model_finder.arm", json!({})).await;
        assert_eq!(s["state"], "armed", "{class:?}");
        d.ok("model_finder.stop", json!({})).await;
        d.until("finished").await;
    }
}

#[test]
fn a_ceiling_typed_for_another_article_unit_or_setup_does_not_count() {
    let on = For {
        design: "Bracket".into(),
        part_number: Some("B-1".into()),
        unit: Some("SN 1".into()),
        setup_sha256: "sha256:1".into(),
    };
    let given = Given {
        percent: 50.0,
        by: Signed::now("A. Person", "Shell".into()),
        reason: "Test".into(),
    };
    let t = Typed {
        on: on.clone(),
        given,
    };
    let mut others = vec![on.clone(); 4];
    others[0].design = "Panel".into();
    others[1].part_number = None;
    others[2].unit = Some("SN 2".into());
    others[3].setup_sha256 = "sha256:2".into();
    for class in HARDWARE {
        assert!(ceiling::rule(class, Some(&t), &on).is_ok());
        for other in others.iter().map(Some).chain([None]) {
            let e = match other {
                Some(o) => ceiling::rule(class, Some(&t), o),
                None => ceiling::rule(class, None, &on),
            };
            assert_eq!(
                e.unwrap_err().reason,
                Some("ceiling_not_typed"),
                "{class:?}"
            );
        }
    }
    let sim = StationClass::HertzforgeSim;
    assert!(ceiling::rule(sim, None, &on).is_ok(), "optional there");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn an_agent_of_any_level_neither_types_nor_lowers_the_ceiling() {
    let d = Desk::new("agent", Some(StationClass::NiReal)).await;
    for level in Level::ALL {
        let agent = Conn {
            id: 2,
            peer: "test".into(),
            agent: Some(AgentClient::for_tests("Bench agent", level)),
        };
        let params = typed(40.0);
        let r = d
            .svc
            .call(
                &agent,
                "model_finder.set_ceiling",
                params.as_object().unwrap(),
            )
            .await;
        assert_eq!(r.unwrap_err().reason, Some("person_only"), "{level:?}");
    }
    let s = d.ok("model_finder.status", json!({})).await;
    assert!(s["ceiling"].get("typed").is_none(), "{s}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn once_armed_the_ceiling_is_only_lowered_and_the_record_and_the_model_have_it() {
    let d = Desk::new("record", Some(StationClass::NiReal)).await;
    d.ok("model_finder.set_ceiling", typed(75.0)).await;
    d.ok("model_finder.arm", json!({})).await;
    let r = d.refused("model_finder.set_ceiling", typed(80.0)).await;
    assert_eq!(r, "ceiling_raise");
    let s = d.ok("model_finder.set_ceiling", typed(60.0)).await["state"].clone();
    assert_eq!(s["ceiling"]["typed"]["given"][1]["percent"], 60, "{s}");
    // Not even back to the one it was armed with.
    let r = d.refused("model_finder.set_ceiling", typed(75.0)).await;
    assert_eq!(r, "ceiling_raise");
    d.ok("model_finder.start", json!({})).await;
    let s = d.until("finished").await;
    closed(&s);
    // The last level asked for was brought down to it, and played.
    assert_eq!(s["end"]["outcome"], "completed", "{}", s["end"]);
    let highest = s["ceiling"]["typed"]["highest_percent"].as_f64().unwrap();
    assert!((highest - 60.0).abs() < 0.1, "{highest}");
    for b in s["bursts"].as_array().unwrap() {
        let percent = 75.0 * 10f64.powf(b["asked_db"].as_f64().unwrap() / 20.0);
        assert!(percent <= 60.1, "{b}");
    }
    let folder = PathBuf::from(s["record"]["folder"].as_str().unwrap());
    let read = |name: &str| -> Value {
        serde_json::from_slice(&std::fs::read(folder.join(name)).unwrap()).unwrap()
    };
    // The setup has it as it was at the arm.
    let setup = read("setup.json");
    let at_arm = &setup["resolved"]["ceiling"]["typed"]["given"];
    assert_eq!(at_arm.as_array().unwrap().len(), 1, "{at_arm}");
    assert_eq!(at_arm[0]["by"], "A. Person");
    let climb = &read("model/model.json")["climb"];
    let kept = &climb["typed_ceiling"];
    assert_eq!(kept["typed"][1]["share"], 0.6, "{kept}");
    assert_eq!(kept["typed"][1]["by"], "A. Person");
    assert_eq!(kept["typed"][1]["seat"], "Shell (controller)");
    assert_eq!(kept["design"], "Bracket");
    assert!((kept["highest_share"].as_f64().unwrap() - 0.6).abs() < 1e-3);
}

/// Under the level of a survey nothing is left to play: the run stops.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn a_ceiling_lowered_under_the_survey_stops_the_run() {
    let d = Desk::new("under", Some(StationClass::NiReal)).await;
    d.ok("model_finder.set_ceiling", typed(50.0)).await;
    d.ok("model_finder.arm", json!({})).await;
    d.ok("model_finder.set_ceiling", typed(2.0)).await;
    let s = d.until("finished").await;
    assert_eq!(s["end"]["outcome"], "operator_stop", "{}", s["end"]);
    assert_eq!(s["exposure"]["driven_s"], 0, "nothing was driven");
}

/// Every reason this rule is refused by, and every new word a run says of it, is in the
/// protocol's description and in its table.
#[test]
fn every_word_of_the_ceiling_is_in_the_protocol() {
    let root = concat!(env!("CARGO_MANIFEST_DIR"), "/../../schema/");
    let read = |f: &str| std::fs::read_to_string(format!("{root}{f}")).unwrap();
    let (schema, table) = (read("protocol.schema.json"), read("PROTOCOL.md"));
    let known = |word: &str| schema.contains(&format!("\"{word}\""));
    for reason in [
        "simulator_only",
        "ceiling_not_typed",
        "ceiling_raise",
        "no_name",
        "wrong_state",
        "ending",
        "not_configured",
        "person_only",
    ] {
        assert!(known(reason), "{reason} is not in the schema");
        let row = |l: &str| l.starts_with('|') && l.contains(&format!("`{reason}`"));
        assert!(table.lines().any(row), "{reason} is in no table");
    }
    for word in ["ceiling_lowered", "lowered"] {
        assert!(
            known(word) && table.contains(&format!("`{word}`")),
            "{word}"
        );
    }
}
