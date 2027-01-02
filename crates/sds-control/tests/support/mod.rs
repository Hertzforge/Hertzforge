//! Shared test support: a protocol client over a real loopback WebSocket, a service
//! started with test options, and the schema checker. A test's data folder is removed when the
//! test passes and kept when it fails; `HERTZFORGE_KEEP_TEST_FOLDERS` keeps them all
//! ([`temp_folder`]).
#![allow(dead_code)]

pub mod finder;
pub mod golden_runs;
pub mod mmix;
pub mod mmix_golden;
pub mod modal;
pub mod msine;
pub mod msine_golden;
pub mod schema;
pub mod stored_kinds;
pub mod stored_model;
pub mod temp_folder;
pub mod traffic;

use futures_util::{SinkExt, StreamExt};
use sds_control::codec::{self, Decoded};
use sds_control::server::{self, Service, ServiceOptions};
use serde_json::{json, Value};
use std::collections::HashMap;
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::net::TcpListener;
use tokio_tungstenite::tungstenite::Message;

pub type Ws =
    tokio_tungstenite::WebSocketStream<tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>>;

/// One event as received: the message, and the decoded arrays of a binary frame.
pub struct Event {
    pub msg: Value,
    pub decoded: Option<Decoded>,
    /// When it was read.
    pub at: Instant,
    /// The frame's size on the socket, bytes.
    pub bytes: usize,
}

impl Event {
    pub fn topic(&self) -> &str {
        self.msg["topic"].as_str().unwrap_or("")
    }
    pub fn data(&self) -> &Value {
        &self.msg["data"]
    }
}

/// The clock the MIMO Mixed check's law calls are timed on in the wire tests. The
/// check runs on the simulator, whose time stands still while a law computes, so
/// a call's budget has nothing to judge there; on the wall clock one late reading
/// from a loaded machine at a tone law's engage ended a case with nothing wrong in it.
pub struct StoppedClock;

impl hertzforge_random::LawClock for StoppedClock {
    fn now_s(&self) -> f64 {
        0.0
    }
}

impl hertzforge_sine::law::LawClock for StoppedClock {
    fn now_s(&self) -> f64 {
        0.0
    }
}

/// The MIMO Mixed check's law calls on the [`StoppedClock`].
pub fn stopped_check_clocks() -> hertzforge_mimo_mixed_laws::MimoMixedCheckClocks {
    hertzforge_mimo_mixed_laws::MimoMixedCheckClocks {
        floor: Arc::new(StoppedClock),
        tones: Arc::new(StoppedClock),
    }
}

/// A port for a listener a test names by number, given to no other test in
/// this process. It is taken from below the ranges the systems give out for
/// port 0: a port asked for that way and let go is given out again, on Windows
/// often at once, to the next listener that asks, and two tests running
/// together then reach each other's service.
pub fn free_port() -> u16 {
    use std::sync::atomic::{AtomicU16, Ordering};
    static NEXT: AtomicU16 = AtomicU16::new(0);
    // Test binaries run at the same time start in different places.
    let start = (std::process::id() as u16).wrapping_mul(131);
    loop {
        let n = NEXT.fetch_add(1, Ordering::Relaxed);
        let port = 20_000 + start.wrapping_add(n) % 10_000;
        if std::net::TcpListener::bind(("127.0.0.1", port)).is_ok() {
            return port;
        }
    }
}

/// An address on this machine that nothing listens on, and that no listener
/// asking for port 0 is given while the test runs ([`free_port`]).
pub fn nobody() -> SocketAddr {
    SocketAddr::from(([127, 0, 0, 1], free_port()))
}

/// Test options: a fixed NI scan, a scratch data directory, the simulator `speed`
/// times real time, and the given orphan timeout and heartbeat.
pub fn options(
    scan: impl sds_control::station::NiScanner + 'static,
    speed: f64,
    timeout: Duration,
    heartbeat: Duration,
) -> ServiceOptions {
    let dir = temp_folder::removed_after(std::env::temp_dir().join(format!(
        "sds-control-test-{}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos(),
        // the clock alone repeats: macOS reads it to the microsecond, and two
        // tests running at once could share a folder and delete it under each other
        {
            use std::sync::atomic::{AtomicUsize, Ordering};
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            NEXT.fetch_add(1, Ordering::Relaxed)
        }
    )));
    ServiceOptions {
        heartbeat,
        timeout,
        scanner: Arc::new(scan),
        data_root: dir.clone(),
        capture_root: Some(dir),
        sim_speed: speed,
        bind: "ws://127.0.0.1:0/".into(),
        // The protocol tests run MIMO on the simulated driver; the wire runs on the
        // controller's service set their own (tests/mimo_service.rs).
        mimo_driver: Some(server::simulated_mimo_driver(speed)),
        // Classical shock likewise runs on the simulated engine here; the wire runs
        // on the controller's service set their own (tests/shock_sim_run.rs).
        shock_engine: Some(server::simulated_shock_engine()),
        // SRS shock likewise (tests/srs_sim_run.rs sets its own).
        srs_engine: Some(server::simulated_srs_engine()),
        // TWR likewise (tests/twr_sim_run.rs sets its own).
        twr_engine: Some(server::simulated_twr_engine()),
        record: Default::default(),
        keep_table: false,
        simulate: false,
        mimo_sine_law_budget: Some(hertzforge_engine::TEST_RELAX_COMPUTE_BUDGET),
        mimo_mixed_check_clocks: Some(stopped_check_clocks()),
        person_grace: server::PERSON_GRACE,
        plant_file_in_mixed_and_twr: false,
    }
}

/// Serve `service` on an ephemeral loopback port.
pub async fn serve(service: Arc<Service>) -> SocketAddr {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap();
    tokio::spawn(server::serve(listener, service));
    addr
}

/// What a wait on a connection the service has closed panics with. The service
/// drops a client it has not heard from for three heartbeats, and whatever its run
/// does then never reaches the client: without this a drop reads as a run that hung.
pub const CLOSED: &str = "the service closed the connection";

pub struct Client {
    pub ws: Ws,
    next_id: i64,
    /// The id of the last request sent.
    pub last_id: i64,
    pub events: Vec<Event>,
    /// The requests sent and not yet answered, by id: their method and params, for
    /// checking the response against the description ([`traffic`]).
    pending: HashMap<i64, (String, Value, bool)>,
    /// The next request's params are sent off the description on purpose
    /// ([`Client::ok_off_description`]): only its answer is checked.
    off_description: bool,
    /// The service closed this connection: nothing more comes on it.
    closed: bool,
}

impl Client {
    pub async fn connect(addr: SocketAddr) -> Client {
        traffic::prime();
        let (mut ws, _) = tokio_tungstenite::connect_async(format!("ws://{addr}/"))
            .await
            .expect("connects");
        match ws.next().await.unwrap().unwrap() {
            Message::Text(t) => {
                let hello: Value = serde_json::from_str(&t).unwrap();
                assert_eq!(hello["service"], "control");
            }
            other => panic!("first frame must be a text hello, got {other:?}"),
        }
        Client {
            ws,
            next_id: 1,
            last_id: 0,
            events: Vec::new(),
            pending: HashMap::new(),
            off_description: false,
            closed: false,
        }
    }

    /// Read one frame within `wait`; events are recorded. `None` on timeout, and
    /// at once when the service has closed the connection (`closed`).
    pub async fn read(&mut self, wait: Duration) -> Option<Value> {
        let Some(msg) = tokio::time::timeout(wait, self.ws.next()).await.ok()? else {
            self.closed = true;
            return None;
        };
        // A pong written to a connection the service has closed fails here.
        match msg.unwrap_or_else(|e| panic!("{CLOSED}: {e}")) {
            Message::Text(t) => {
                let v: Value = serde_json::from_str(&t).unwrap();
                self.answered(&v);
                if v["type"] == "event" {
                    traffic::assert_event(v["topic"].as_str().unwrap_or(""), &v["data"], false);
                    self.events.push(Event {
                        msg: v.clone(),
                        decoded: None,
                        at: Instant::now(),
                        bytes: t.len(),
                    });
                }
                Some(v)
            }
            Message::Binary(b) => {
                // Binary responses are kept too, for their arrays.
                let decoded = codec::decode(&b).expect("binary frames decode");
                let v = decoded.message.clone();
                self.answered(&v);
                if v["type"] == "event" {
                    traffic::assert_event(v["topic"].as_str().unwrap_or(""), &v["data"], true);
                }
                self.events.push(Event {
                    msg: v.clone(),
                    decoded: Some(decoded),
                    at: Instant::now(),
                    bytes: b.len(),
                });
                Some(v)
            }
            _ => Some(Value::Null),
        }
    }

    /// A response to a request this client sent is checked against the protocol
    /// description.
    fn answered(&mut self, v: &Value) {
        if v["type"] != "response" {
            return;
        }
        if let Some((method, params, with_params)) =
            v["id"].as_i64().and_then(|id| self.pending.remove(&id))
        {
            traffic::assert_described_with(&method, &params, v, with_params);
        }
    }

    /// Send a request and wait for its response.
    ///
    /// The tests describe a MIMO Shock, Sine or Mixed run's simulator model with
    /// the configuration (`"simulator": {"plant"}` or `{"structure"}`), as the
    /// protocol once took it. The service now takes the model from the station
    /// (`station.select` with `simulator`), so a configure that carries one has it
    /// moved onto the station first, and the configuration is sent without it.
    /// [`Client::call_raw`] sends a request as it is.
    pub async fn call(&mut self, method: &str, mut params: Value) -> Value {
        let model = match method {
            "mimo_shock.configure" => Some(("plant", "shock_plant")),
            "mimo_sine.configure" | "mimo_mixed.configure" => Some(("structure", "sine_structure")),
            _ => None,
        };
        if let Some((key, station_key)) = model {
            let sim = params
                .get_mut("config")
                .and_then(Value::as_object_mut)
                .and_then(|c| c.remove("simulator"));
            if let Some(sim) = sim {
                let name = sim.get(key).cloned().unwrap_or(Value::Null);
                // The hidden station.select is on the description: an off-description
                // mark is the caller's call's, kept for it.
                let off = std::mem::take(&mut self.off_description);
                let r = self
                    .call_raw(
                        "station.select",
                        json!({"kind": "sim", "simulator": {station_key: name}}),
                    )
                    .await;
                self.off_description = off;
                if r.get("error").is_some() {
                    self.off_description = false;
                    return r;
                }
            }
        }
        self.call_raw(method, params).await
    }

    /// Send a request as it is and wait for its response.
    pub async fn call_raw(&mut self, method: &str, params: Value) -> Value {
        let id = self.next_id;
        self.last_id = id;
        self.next_id += 1;
        let with_params = !std::mem::take(&mut self.off_description);
        self.pending
            .insert(id, (method.to_owned(), params.clone(), with_params));
        let req = json!({"type": "request", "id": id, "method": method, "params": params});
        self.ws.send(Message::Text(req.to_string())).await.unwrap();
        let deadline = Instant::now() + Duration::from_secs(60);
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let Some(m) = self.read(left).await else {
                assert!(!self.closed, "{CLOSED} before it answered {method}");
                panic!("no answer to {method} within 60 s");
            };
            if m["type"] == "response" && m["id"] == id {
                return m;
            }
        }
    }

    /// Send a request without waiting for its response; its id ([`Client::answer`]
    /// reads the response).
    pub async fn send(&mut self, method: &str, params: Value) -> i64 {
        let id = self.next_id;
        self.last_id = id;
        self.next_id += 1;
        let with_params = !std::mem::take(&mut self.off_description);
        self.pending
            .insert(id, (method.to_owned(), params.clone(), with_params));
        let req = json!({"type": "request", "id": id, "method": method, "params": params});
        self.ws.send(Message::Text(req.to_string())).await.unwrap();
        id
    }

    /// [`Client::send`] with params the description may not allow, sent on purpose:
    /// the answer is checked against the description, the params are not.
    pub async fn send_off_description(&mut self, method: &str, params: Value) -> i64 {
        self.off_description = true;
        self.send(method, params).await
    }

    /// Read until the response to request `id`. `None` when it has not come within
    /// `wait`, or the service closed the connection.
    pub async fn answer(&mut self, id: i64, wait: Duration) -> Option<Value> {
        let deadline = Instant::now() + wait;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() {
                return None;
            }
            match self.read(left).await {
                Some(m) if m["type"] == "response" && m["id"] == id => return Some(m),
                Some(_) => {}
                None if Instant::now() < deadline => return None, // closed
                None => {}
            }
        }
    }

    /// [`Client::ok`] with params the description does not allow, sent to show the
    /// service ignores them: the answer is checked against the description, the
    /// params are not.
    pub async fn ok_off_description(&mut self, method: &str, params: Value) -> Value {
        self.off_description = true;
        self.ok(method, params).await
    }

    /// The result, or a panic naming the error.
    pub async fn ok(&mut self, method: &str, params: Value) -> Value {
        let r = self.call(method, params).await;
        if r.get("error").is_some() {
            panic!("{method} failed: {}", r["error"]);
        }
        r["result"].clone()
    }

    /// Send `method` until the run takes it: a refusal because the run is not
    /// ready for it yet (`not_yet`, `wrong_state`) waits a little and sends it
    /// again, within `wait`.
    #[allow(dead_code)]
    pub async fn ok_when_ready(&mut self, method: &str, params: Value, wait: Duration) -> Value {
        let start = Instant::now();
        loop {
            let r = self.call(method, params.clone()).await;
            let Some(e) = r.get("error") else {
                return r["result"].clone();
            };
            let waits = matches!(e["reason"].as_str(), Some("not_yet" | "wrong_state"));
            if !waits || start.elapsed() > wait {
                panic!("{method} failed: {e}");
            }
            self.pump(Duration::from_millis(50)).await;
        }
    }

    /// The error's reason.
    pub async fn refused(&mut self, method: &str, params: Value) -> Value {
        let r = self.call(method, params).await;
        assert!(r.get("error").is_some(), "{method} was not refused: {r}");
        r["error"].clone()
    }

    /// Read until an event satisfies `pred` (recorded events are checked first).
    pub async fn wait_for(
        &mut self,
        what: &str,
        wait: Duration,
        pred: impl Fn(&Event) -> bool,
    ) -> usize {
        if let Some(i) = self.events.iter().position(&pred) {
            return i;
        }
        let start = Instant::now();
        let deadline = start + wait;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            if left.is_zero() || self.closed {
                // Say what was seen, so a run that ended some other way (a fault, a
                // refusal, a stop) is told apart from one that never answered.
                let seen = self.events.len();
                let last = self
                    .events
                    .iter()
                    .rev()
                    .find(|e| e.topic().ends_with(".status") || e.topic().ends_with(".state"))
                    .or(self.events.last())
                    .map(|e| {
                        let mut data = e.data().to_string();
                        data.truncate(6000);
                        format!(
                            "the last {} at +{:.1}s: {data}",
                            e.topic(),
                            e.at.duration_since(start).as_secs_f64()
                        )
                    })
                    .unwrap_or_else(|| "no events at all".into());
                assert!(
                    !self.closed,
                    "{CLOSED} before an event for {what}; {seen} events seen, {last}"
                );
                panic!("no event for {what} within {wait:?}; {seen} events seen, {last}");
            }
            if self.read(left).await.is_some() {
                if let Some(i) = self.events.iter().position(&pred) {
                    return i;
                }
            }
        }
    }

    /// Wait for a `random.state` event whose state is `state`.
    pub async fn wait_state(&mut self, state: &str, wait: Duration) -> Value {
        let i = self
            .wait_for(&format!("random.state {state}"), wait, |e| {
                e.topic() == "random.state" && e.data()["state"] == state
            })
            .await;
        self.events[i].data().clone()
    }

    /// Wait for a `random.state` event in `phase`.
    pub async fn wait_phase(&mut self, phase: &str, wait: Duration) -> Value {
        let i = self
            .wait_for(&format!("random.state phase {phase}"), wait, |e| {
                e.topic() == "random.state" && e.data()["phase"] == phase
            })
            .await;
        self.events[i].data().clone()
    }

    /// Keep reading (answering pings) for `d`.
    pub async fn pump(&mut self, d: Duration) {
        let deadline = Instant::now() + d;
        while Instant::now() < deadline {
            let left = deadline.saturating_duration_since(Instant::now());
            let _ = self.read(left).await;
        }
    }

    /// The decoded arrays of the response to request `id`, when it came as a binary
    /// frame.
    pub fn decoded_response(&self, id: &Value) -> Option<&Decoded> {
        self.events
            .iter()
            .rev()
            .find(|e| e.msg["type"] == "response" && &e.msg["id"] == id)
            .and_then(|e| e.decoded.as_ref())
    }

    pub fn of_topic(&self, topic: &str) -> Vec<&Event> {
        self.events.iter().filter(|e| e.topic() == topic).collect()
    }
}

/// A finished state's run-folder log, once its record is complete.
pub async fn record_log(state: &Value) -> Vec<Value> {
    let folder = msine::folder(state);
    msine::complete(&folder).await;
    std::fs::read_to_string(folder.join("log.jsonl"))
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// The last run-folder log entry whose `data.<key>` is `value`.
pub fn logged<'a>(log: &'a [Value], key: &str, value: &str) -> &'a Value {
    log.iter()
        .rev()
        .find(|e| e["data"][key] == value)
        .unwrap_or_else(|| panic!("no entry with {key} {value} in the log: {log:?}"))
}

/// The log says that `verb`, a stop or an abort, was asked for, and calls it no fault. The
/// station's own word on it is there only when the signal met it inside a call.
#[allow(dead_code)]
pub fn assert_requested_end(log: &[Value], verb: &str) {
    let words = format!("The run's {verb} was asked for");
    let said = |e: &&Value| e["kind"] == verb && e["text"].as_str().unwrap().contains(&words);
    assert!(log.iter().filter(said).count() <= 1, "{verb}: {log:?}");
    let asked = format!("{verb} requested by ");
    assert!(log
        .iter()
        .any(|e| e["kind"] == "operator" && e["text"].as_str().unwrap().starts_with(&asked)));
    for e in log {
        let text = e["text"].as_str().unwrap();
        assert_ne!(e["kind"], "trip", "{verb}: {e}");
        assert!(!text.contains("faulted") && !text.contains("signal"), "{e}");
    }
}

/// Each `(key, value)` names the run-folder log entries of one command (`kind`
/// is the entry's kind; any other key is in its `data`): there is at least one,
/// and every one names `by` as its sender.
#[allow(dead_code)]
pub fn assert_sent_by(log: &[Value], commands: &[(&str, &str)], by: &str) {
    for (key, value) in commands {
        let of = |e: &&Value| {
            if *key == "kind" {
                e["kind"] == *value
            } else {
                e["data"][key] == *value
            }
        };
        let entries: Vec<&Value> = log.iter().filter(of).collect();
        assert!(
            !entries.is_empty(),
            "no entry with {key} {value} in the log: {log:?}"
        );
        for e in entries {
            assert_eq!(e["data"]["by"], *by, "{key} {value}: {e}");
        }
    }
}

/// The texts a run shows of itself: its run-folder log entries' and its end's
/// message and reason (`state` is a state answer or event with an `end`).
#[allow(dead_code)]
pub fn texts_of<'a>(log: &'a [Value], state: &'a Value) -> Vec<&'a str> {
    let end = &state["end"];
    log.iter()
        .map(|e| &e["text"])
        .chain([&end["message"], &end["reason"]])
        .filter_map(Value::as_str)
        .collect()
}

/// No text words a command's sender as the operator: a stop, an abort or a
/// mode change is a command, and the entry's data names who sent it.
#[allow(dead_code)]
pub fn names_no_operator(texts: &[&str]) {
    for t in texts {
        let l = t.to_lowercase();
        for w in [
            "the operator",
            "operator stop",
            "operator abort",
            "operator takeover",
            "operator_stop by",
            "operator_abort by",
        ] {
            assert!(!l.contains(w), "{w:?} in {t:?}: {texts:?}");
        }
    }
}

/// The texts of a `<module>.log` answer's entries, in order.
pub fn log_texts(log: &Value) -> Vec<String> {
    log["entries"]
        .as_array()
        .expect("the log's entries")
        .iter()
        .map(|e| e["text"].as_str().unwrap_or_default().to_owned())
        .collect()
}

/// A Random configuration for the simulator: the classic ramp-and-plateau profile,
/// 8192 Hz, 16 Hz lines, a half-second control loop of 8 averages, the protocol's
/// soft start and level ramp, and a short shutdown ramp.
///
/// Eight averages, not two: the controller restarts its accumulated control
/// estimate on every loop of a level ramp, so the first loop judged after a ramp is
/// a single loop's estimate. At two averages (4 degrees of freedom) about one line
/// in eleven reads below a -6 dB abort floor by chance, and the 10-line envelope
/// abort trips at the end of every ramp on a perfect plant.
pub fn sim_config(mode: &str, levels: Value, full_level_s: f64) -> Value {
    json!({
        "title": "Protocol Random",
        "profile": {
            "breakpoints": [
                {"freq_hz": 20, "psd_g2_hz": 0.01},
                {"freq_hz": 80, "slope_db_oct": 3},
                {"freq_hz": 350, "psd_g2_hz": 0.04},
                {"freq_hz": 2000, "slope_db_oct": -3}
            ],
            "alarm_db": [3, 3], "abort_db": [6, 6]
        },
        "acquisition": {"fs_hz": 8192, "n_pts": 512, "n_avg": 8},
        "schedule": {"mode": mode, "levels": levels, "full_level_s": full_level_s},
        "control": {
            "review_after_sysid": false, "drive_ceiling_vrms": 20,
            "shutdown_ramp_s": 0.75, "pretest": {"averages": 4}
        },
        "limits": [],
        "feasibility": null
    })
}

/// The simulator's standard 4 by 4 modal plant written as a plant file in `dir`
/// (`docs/plant-file.md`): its outputs are accelerations in g at `1X+` to `4X+`, and
/// its drives are at `5Z+` to `8Z+`. Answers the file's path and the SHA-256 of its
/// bytes, as `station.select` takes them under `simulator.plant`.
pub fn plant_file(dir: &std::path::Path) -> (String, String) {
    write_plant(
        &dir.join("four-by-four.json"),
        "Four by four",
        hertzforge_hal_sim::plants::StandardPlant::Modal4x4,
        &[1, 2, 3, 4].map(|k| format!("{k}X+")),
        &[5, 6, 7, 8].map(|k| format!("{k}Z+")),
    )
}

/// One of the simulator's standard modal plants as a plant file at `path`, its outputs
/// in g and its drives in V at the degrees of freedom given. Answers as [`plant_file`].
pub fn write_plant(
    path: &std::path::Path,
    name: &str,
    plant: hertzforge_hal_sim::plants::StandardPlant,
    outputs: &[String],
    drives: &[String],
) -> (String, String) {
    use sha2::{Digest, Sha256};
    let hertzforge_hal_sim::PlantModel::Modal(plant) = plant.build().model else {
        panic!("the plant is modal");
    };
    assert!(
        plant.softening.is_none()
            && plant.discretization == hertzforge_hal_sim::Discretization::Biquad,
        "the file below writes neither"
    );
    let modes: Vec<Value> = plant
        .modes
        .iter()
        .map(|m| {
            json!({"f_hz": m.f_hz, "q": m.q, "drive_shape": m.input_shape,
            "output_shape": m.output_shape,
            "response": match m.response {
                hertzforge_hal_sim::ModeResponse::Acceleration => "acceleration",
                _ => "bandpass",
            }})
        })
        .collect();
    let text = json!({
        "kind": "modal", "name": name,
        "outputs": outputs.iter().map(|d| json!({"dof": d, "quantity": "acceleration",
                                                 "unit": "g"})).collect::<Vec<_>>(),
        "drives": drives.iter().map(|d| json!({"dof": d, "unit": "V"})).collect::<Vec<_>>(),
        "modes": modes,
        "feedthrough": plant.feedthrough,
        "residual": plant.residual,
        "transport_delay_samples": plant.transport_delay_samples,
    })
    .to_string();
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, &text).unwrap();
    let sha256 = Sha256::digest(text.as_bytes())
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    (path.display().to_string(), sha256)
}

/// A channel table row at node `node` along `direction`, as the plant of
/// [`plant_file`] finds it: a drive in V, any other role an acceleration in g.
pub fn plant_row(index: u32, role: &str, node: u32, direction: &str) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": format!("{role} {node}{direction}"),
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
        "range_max": if drive { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null},
        "node": node, "direction": direction
    })
}

/// A `spectrogram` view as received.
pub struct Gram {
    pub view: Value,
    pub edges: Vec<f64>,
    pub times: Vec<f64>,
    pub values: Vec<f64>,
}

impl Gram {
    /// The first view of the frame's plot `id`.
    pub fn of(e: &Event, id: &str) -> Gram {
        let plots = e.data()["plots"].as_array().unwrap();
        let plot = plots.iter().find(|p| p["id"] == id).unwrap();
        let view = plot["views"][0].clone();
        assert_eq!(view["view"], "spectrogram", "{plot}");
        let d = e.decoded.as_ref().expect("a binary frame");
        let of = |k: &str| d.array(&view[k]).unwrap().to_f64();
        let g = Gram {
            edges: of("edges"),
            times: of("times"),
            values: of("values"),
            view: view.clone(),
        };
        assert_eq!(g.values.len(), g.times.len() * (g.edges.len() - 1));
        assert!(g.times.windows(2).all(|w| w[1] > w[0]));
        g
    }
    pub fn row(&self, r: usize) -> &[f64] {
        let n = self.edges.len() - 1;
        &self.values[r * n..(r + 1) * n]
    }
    /// The largest level of row `r`, and the column it is in as its two edges.
    pub fn peak(&self, r: usize) -> (f64, f64, f64) {
        let row = self.row(r);
        let c = (0..row.len())
            .max_by(|a, b| row[*a].total_cmp(&row[*b]))
            .unwrap();
        (row[c], self.edges[c], self.edges[c + 1])
    }
    /// The mean square of row `r` from `lo` to `hi` Hz, of a density.
    pub fn mean_square(&self, r: usize, lo: f64, hi: f64) -> f64 {
        self.row(r)
            .iter()
            .zip(self.edges.windows(2))
            .map(|(v, e)| v * (e[1].min(hi) - e[0].max(lo)).max(0.0))
            .sum()
    }
}

/// A `spectrum` view's first series as received.
pub fn first_series(e: &Event, id: &str) -> (Vec<f64>, Vec<f64>) {
    let plots = e.data()["plots"].as_array().unwrap();
    let plot = plots.iter().find(|p| p["id"] == id).unwrap();
    let s = &plot["views"][0]["series"][0];
    let d = e.decoded.as_ref().expect("a binary frame");
    let of = |k: &str| d.array(&s[k]).unwrap().to_f64();
    (of("x"), of("y"))
}

/// A finished run a band ended: how it ended, and the level it was at, dB. With a band no
/// control can hold, that is the first level of the schedule that has its aborts on.
pub fn ended_by_a_band(end: &Value) -> f64 {
    let e = &end["end"];
    assert!(
        matches!(e["outcome"].as_str(), Some("aborted" | "safe_stop")),
        "no abort ended it: {e}"
    );
    e["level_db"].as_f64().unwrap_or_else(|| panic!("{e}"))
}
