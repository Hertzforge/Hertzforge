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
