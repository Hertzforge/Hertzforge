//! Model Finder settings and moments at the edges of what a client can send: each is
//! refused with a reason, and the service goes on.

mod support;

use serde_json::{json, Value};
use support::finder::{config, Bench};

/// A longer frame than the service has memory for ended the process, whatever ran on it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_frame_too_long_for_memory_is_refused() {
    let mut b = Bench::new("edge-frame", 0.0, 0.0).await;
    for n_pts in [1u64 << 21, 1 << 53, 1 << 63] {
        let mut c = config();
        c["estimation"]["n_pts"] = json!(n_pts);
        let e = b
            .person
            .refused("model_finder.configure", json!({"config": c}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        assert!(
            e["message"].as_str().unwrap().contains("64 to 1048576"),
            "{e}"
        );
    }
    let s: Value = b.person.ok("model_finder.status", json!({})).await;
    assert_eq!(s["state"], "none", "{s}");
}

/// The size of a reference is a client's number: a huge one was an internal error.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reference_of_too_many_channels_is_refused_by_its_shape() {
    let mut b = Bench::new("edge-reference", 0.0, 0.0).await;
    for n in [5u64, 1 << 40, 1 << 53, u64::MAX] {
        let mut c = config();
        c["series"][0]["reference"]["n"] = json!(n);
        let e = b
            .person
            .refused("model_finder.configure", json!({"config": c}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        let said = e["message"].as_str().unwrap();
        assert!(said.contains("An inline reference of"), "{e}");
    }
}

/// A burst too short for its drives was refused in terms no setting has.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_too_short_for_its_drives_says_how_long_it_must_be() {
    let mut b = Bench::new("edge-burst", 0.0, 0.0).await;
    let mut c = config();
    c["levels"]["burst_frames"] = json!(8);
    let e = b
        .person
        .refused("model_finder.configure", json!({"config": c}))
        .await;
    let said = e["message"].as_str().unwrap();
    assert!(
        said.contains("A burst of 8 frames can not tell 4 drives apart; it averages at least 12."),
        "{e}"
    );
}

/// A run with such a number climbed to its end and stored no model.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_number_no_model_can_hold_is_refused_before_the_run() {
    let mut b = Bench::new("edge-number", 0.0, 0.0).await;
    let mut budget = config();
    budget["levels"]["exposure_budget_s"] = json!(1e300);
    let mut mass = config();
    mass["channels"]["article_mass_lb"] = json!(1e300);
    for (c, at) in [
        (budget, "config.levels.exposure_budget_s"),
        (mass, "config.channels.article_mass_lb"),
    ] {
        let e = b
            .person
            .refused("model_finder.configure", json!({"config": c}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        assert!(e["message"].as_str().unwrap().contains(at), "{e}");
    }
    // A seed may be any whole number: it is kept as text.
    let mut seed = config();
    seed["seed"] = json!(u64::MAX);
    b.person
        .ok("model_finder.configure", json!({"config": seed}))
        .await;
}
