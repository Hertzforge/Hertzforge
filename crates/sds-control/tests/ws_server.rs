//! The service over a real loopback WebSocket: hello, the four methods, errors, and
//! the `random.display` stream of a paced SIM run.

use futures_util::{SinkExt, StreamExt};
use sds_control::codec;
use sds_control::server::{self, Service, ServiceOptions};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::time::{Duration, Instant};
use tokio::net::TcpListener;
use tokio_tungstenite::tungstenite::Message;

/// The longest wait for an answer or an event. Each frame has its own limit in
/// [`Client::read`], but a heartbeat ping is a frame, so that limit alone never ends a
/// wait for something that does not come.
const WAIT: Duration = Duration::from_secs(30);

type Ws =
    tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>;

/// The service on a data folder of its own: with none named it would open the user's.
fn service() -> std::sync::Arc<Service> {
    static NEXT: AtomicUsize = AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, Ordering::Relaxed);
    let name = format!("sds-control-ws-server-{}-{n}", std::process::id());
    let root = std::env::temp_dir().join(name);
    Service::with_options(ServiceOptions {
        data_root: root.clone(),
        capture_root: Some(root),
        heartbeat: std::time::Duration::from_secs(60),
        ..ServiceOptions::default()
    })
}

struct Client {
    ws: Ws,
    next_id: i64,
    events: Vec<Value>,
}

impl Client {
    async fn connect() -> (Client, Value) {
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(server::serve(listener, service()));
        let (mut ws, _) = tokio_tungstenite::connect_async(format!("ws://{addr}/"))
            .await
            .expect("connects");
        let hello = match ws.next().await.unwrap().unwrap() {
            Message::Text(t) => serde_json::from_str(&t).unwrap(),
            other => panic!("first frame must be a text hello, got {other:?}"),
        };
        (
            Client {
                ws,
                next_id: 1,
                events: Vec::new(),
            },
            hello,
        )
    }

    /// Read one frame: a text message, or a decoded binary event (every event recorded).
    async fn read(&mut self) -> Option<Value> {
        let msg = tokio::time::timeout(WAIT, self.ws.next())
            .await
            .expect("a frame within 30 s")
            .expect("the service keeps the connection open")
            .expect("frame ok");
        match msg {
            Message::Text(t) => {
                let m: Value = serde_json::from_str(&t).unwrap();
                if m["type"] == "event" {
                    self.events.push(m.clone());
                }
                Some(m)
            }
            Message::Binary(b) => {
                let decoded = codec::decode(&b).expect("binary frames decode");
                // Keep the decoded arrays' lengths with the event for structure checks.
                let mut ev = decoded.message.clone();
                let lens: Vec<Value> = decoded
                    .arrays
                    .values()
                    .map(|a| json!(a.data.len()))
                    .collect();
                ev["_array_lengths"] = Value::Array(lens);
                self.events.push(ev.clone());
                Some(ev)
            }
            _ => None,
        }
    }

    async fn call(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.next_id += 1;
        let req = json!({"type": "request", "id": id, "method": method, "params": params});
        self.ws.send(Message::Text(req.to_string())).await.unwrap();
        let answer = async {
            loop {
                if let Some(m) = self.read().await {
                    if m["type"] == "response" && m["id"] == id {
                        return m;
                    }
                }
            }
        };
        tokio::time::timeout(WAIT, answer)
            .await
            .unwrap_or_else(|_| panic!("no answer to {method} within {WAIT:?}"))
    }

    /// The first event whose state is `state`, from the events already read or the ones
    /// still to come: an event sent before an answer is read by the `call` that waited
    /// for the answer.
    async fn event_in_state(&mut self, state: &str) -> Value {
        let event = async {
            loop {
                if let Some(ev) = self.events.iter().find(|e| e["data"]["state"] == state) {
                    return ev.clone();
                }
                self.read().await;
            }
        };
        tokio::time::timeout(WAIT, event)
            .await
            .unwrap_or_else(|_| panic!("no event with state {state} within {WAIT:?}"))
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn hello_methods_errors_and_a_live_display_stream() {
    let (mut c, hello) = Client::connect().await;
    assert_eq!(
        hello,
        json!({"type": "hello", "protocol": "sds/1", "service": "control",
                             "version": sds_control::protocol::VERSION, "interface": "2.4"})
    );

    let r = c.call("sim.state", json!({})).await;
    assert_eq!(r["result"], json!({"state": "idle", "run_id": null}));

    let r = c.call("sim.profiles", json!({})).await;
    let profiles = r["result"]["profiles"].as_array().unwrap();
    assert!(profiles.len() >= 2);
    for p in profiles {
        for key in ["id", "title", "summary"] {
            assert!(p[key].is_string(), "profile lacks {key}: {p}");
        }
    }

    let r = c.call("no.such", json!({})).await;
    assert_eq!(r["error"]["code"], "unknown_method");
    let r = c.call("sim.start", json!({"profile": "nope"})).await;
    assert_eq!(r["error"]["code"], "not_found");
    assert!(r["error"]["message"]
        .as_str()
        .unwrap()
        .contains("ramp_plateau"));
    let r = c
        .call(
            "sim.start",
            json!({"profile": "ramp_plateau", "level_db": 40}),
        )
        .await;
    assert_eq!(r["error"]["code"], "bad_request");

    let r = c
        .call(
            "sim.start",
            json!({"profile": "ramp_plateau", "level_db": 0, "speed": 1}),
        )
        .await;
    let run_id = r["result"]["run_id"].as_str().expect("run_id").to_owned();
    assert_eq!(r["result"]["source"], "SIM");
    let r = c
        .call("sim.start", json!({"profile": "ramp_plateau"}))
        .await;
    assert_eq!(r["error"]["code"], "refused", "one run at a time");

    // About five events a second while running.
    let t0 = Instant::now();
    let before = c.events.len();
    while t0.elapsed() < Duration::from_millis(2100) {
        c.read().await;
    }
    let streamed = &c.events[before..];
    assert!(
        (8..=13).contains(&streamed.len()),
        "{} events in 2.1 s",
        streamed.len()
    );
    for ev in streamed {
        assert_eq!(ev["type"], "event");
        assert_eq!(ev["topic"], "random.display");
        let d = &ev["data"];
        assert_eq!(d["run_id"], run_id.as_str());
        assert_eq!(d["source"], "SIM");
        assert_eq!(d["state"], "running");
        assert_eq!(d["views"][0]["view"], "spectrum");
        assert_eq!(d["views"][1]["view"], "reading");
        assert!(ev.get("arrays").is_none(), "decoder drops the arrays list");
    }
    let seqs: Vec<u64> = streamed
        .iter()
        .map(|e| e["seq"].as_u64().unwrap())
        .collect();
    assert!(seqs.windows(2).all(|w| w[1] > w[0]), "{seqs:?}");
    let elapsed = streamed.last().unwrap()["data"]["elapsed_s"]
        .as_f64()
        .unwrap();
    assert!(
        (1.0..=2.3).contains(&elapsed),
        "paced: {elapsed} simulated s after ~2.1 s"
    );

    let r = c.call("sim.stop", json!({})).await;
    assert_eq!(r["result"]["state"], "stopped");
    // The stream ends with a stopped event that says why. It can come before the answer.
    let stopped = c.event_in_state("stopped").await;
    assert_eq!(stopped["type"], "event");
    assert_eq!(stopped["data"]["outcome"], "operator_stop");
    // The reason names the stop command, not the operator.
    let reason = stopped["data"]["reason"].as_str().unwrap();
    assert!(
        reason.starts_with("stopped on command ") && !reason.contains("operator"),
        "{reason}"
    );

    let r = c.call("sim.state", json!({})).await;
    assert_eq!(r["result"]["state"], "stopped");
    assert_eq!(r["result"]["run_id"], run_id.as_str());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn malformed_frames_get_bad_request_not_silence() {
    let (mut c, _) = Client::connect().await;
    c.ws.send(Message::Text("not json".into())).await.unwrap();
    let r = c.read().await.unwrap();
    assert_eq!(r["error"]["code"], "bad_request");
    assert_eq!(r["id"], sds_control::protocol::UNREADABLE_ID);
    c.ws.send(Message::Text(
        json!({"type": "request", "id": 9}).to_string(),
    ))
    .await
    .unwrap();
    let r = c.read().await.unwrap();
    assert_eq!(
        (r["id"].as_i64(), r["error"]["code"].as_str()),
        (Some(9), Some("bad_request"))
    );
}
