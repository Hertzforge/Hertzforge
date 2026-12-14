//! The MIMO TWR bench driver: the rows of the NI loopback bench (four outputs jumpered to four
//! inputs) and of the passive network, each a run through the control service's own protocol,
//! each stating its requirement before it runs, then judged and printed as a row with its
//! measured numbers.
//!
//! ```text
//! # rehearsal: an in-process control service on the simulator's linear 4 by 4 plate
//! cargo run -p sds-control --example mimo_twr_bench -- --rehearse [--python <python>] [--out <dir>]
//! # the bench: a control service already running on the NI station, its two modules named
//! cargo run --release -p sds-control --example mimo_twr_bench -- --url ws://127.0.0.1:8793/ \
//!     --ni <input module>,<output module> --fs <hz> --out <dir> [--python <python>]
//! ```
//!
//! Options: `--rows W1,W3` runs only the rows named (the first run on a station is W1 alone);
//! `--out <dir>` writes each row's requirement, result, numbers and end state as a file, and
//! `rows.json` with every row; `--fs <hz>` the station's rate (stated always: the reference set
//! is written at it; 8192 by default); `--stop-bound A,B,Q,R` the parts of the stop bound
//! `A x B - 1 + Q + R`, frames (see W5); `--network` names the passive network in place of the
//! jumpers (the alignment row then reports the gains and delays without judging them equal).
//!
//! The table is four control rows (inputs 1 to 4, 1 V reads 1 unit) and four drive rows
//! (outputs 5 to 8). Every drive has an explicit `ceiling_vpk` of [`OUTPUT_LIMIT_V`], the bench
//! contract's output limit, and every reference is [`REFERENCE_RMS`] rms, so the steady drive on
//! the jumpers is under half the limit. Before anything is configured the driver checks every
//! row's configuration and refuses to start if any drive has no ceiling or one over the limit.
//! Every row reads each drive's peak as played and fails over the limit. IEPE is off on every
//! row. On NI the driver stops at the first row that fails, aborts any live run (the station
//! tapers every output to zero) and prints the rows not run; the rehearsal runs every row.
//!
//! The rows: W1 record timing and alignment between channels, with the rate stated; W2 the
//! ladder; W3 the drive ceilings; W4 each guard tripping (the envelope, a limit channel, the
//! peak-rise cap, the first-drive ratio); W5 stop and abort, and the trip's latency against the
//! bound; W6 a dropped controller; W7 the hold against the output buffer's cover; W8 a law file
//! arming only when checked; W9 the run record and its conversion.
//!
//! The rehearsal runs on the simulator's `twr-linear-4x4`, a coupled plate, not a twin of the
//! jumpers: there W1 judges the record's timing and reports the cross-channel delays without
//! judging them, and nothing here is evidence about hardware until it has run on the bench.

use futures_util::{SinkExt, StreamExt};
use sds_control::server::{self, Service, ServiceOptions};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use tokio_tungstenite::tungstenite::Message;

/// The bench contract's output limit, V peak: every drive's ceiling, never passed.
const OUTPUT_LIMIT_V: f64 = 1.0;
/// Every reference's rms, in its unit (1 V on the jumpers).
const REFERENCE_RMS: f64 = 0.1;
/// The identification's most drive, V rms.
const ID_DRIVE_VRMS: f64 = 0.1;
/// The record's section, seconds.
const SECTION_S: f64 = 1.5;
/// The reference's band, Hz.
const BAND_HZ: (f64, f64) = (20.0, 2000.0);
/// W3's ceilings, V peak: under the drive any reference here needs.
const W3_CEILING_V: f64 = 0.02;
/// W4b's limit bound, in input 4's unit: 14 times the input's noise floor (about 0.0007 peak)
/// and under the identification excitation's peak on drive 8 (about 0.045 V on the jumpers at
/// the first rung's level, W4b's identification level).
const W4B_LIMIT_PEAK: f64 = 0.01;
/// W5a's tone, Hz: over the band's top, so no drive carries it and no structure answers it,
/// and under half of each rate the bench uses (8192 and 12800 Hz).
const W5_TONE_HZ: f64 = 3000.0;
/// W5a's tone's amplitude in control 4's reference, at full level, in its unit.
const W5_TONE_V: f64 = 0.15;
/// W5a's envelope abort band, a fraction of each control's reference peak: on control 4 (about
/// 0.55 with the tone) about 0.08 at full level, about half the tone's amplitude. Every control
/// is judged against it, so it sits well over the first play's error before the tone: about
/// 0.7 percent of the peak on the jumpers, about 7 percent on the simulator's plate.
const W5_ABORT_FRAC: f64 = 0.15;
/// W5a's gate, percent: over the tone's share of control 4's reference (about 75 percent), so
/// the prediction does not hold and the watch judges control 4 against its own reference.
const W5_GATE_PCT: f64 = 100.0;
/// W5a: drive 8 at the trip, its peak over the block before it, is at least this, V (14 times
/// the input's noise floor).
const W5_DRIVE_MIN_V: f64 = 0.01;
/// W4c's cap on a correction's peak rise, dB.
const W4C_RISE_DB: f64 = 0.01;
/// The structure the rehearsal plays.
const SIM_STRUCTURE: &str = "twr-linear-4x4";
/// The stop bound's parts on the simulator at the default budget, 8192 Hz and a 128-frame
/// block (`A`, `B`, `Q`, `R`; hertzforge-shock-host's watched fire states them).
const SIM_STOP_BOUND: [usize; 4] = [7, 128, 0, 917];
/// An input under this, in its unit, reads as zero on the jumpers.
const ZERO_UNITS: f64 = 0.005;

/// A connection to the control service. The service closes a connection that sends nothing for
/// three heartbeats (15 s), so no connection is left idle while another works: every wait polls.
/// Nothing here panics: a request with no answer marks the connection lost, and a refused
/// request the row needed is kept as the row's fault, so the row fails with the reason.
struct Client {
    ws: tokio_tungstenite::WebSocketStream<
        tokio_tungstenite::MaybeTlsStream<tokio::net::TcpStream>,
    >,
    next: i64,
    /// Why the connection is gone, once a request had no answer.
    lost: Option<String>,
    /// The first refusal of a request the row needed, since the row began.
    fault: Option<String>,
    /// The lease of the last claim, so a lost controller can take its seat back.
    lease: Option<String>,
    /// The session's timeout as the service states it at a claim, s.
    timeout_s: f64,
}

impl Client {
    async fn connect(url: &str) -> Result<Client, String> {
        let (mut ws, _) = tokio_tungstenite::connect_async(url)
            .await
            .map_err(|e| format!("no connection to {url}: {e}"))?;
        let _hello = ws.next().await;
        Ok(Client {
            ws,
            next: 1,
            lost: None,
            fault: None,
            lease: None,
            timeout_s: 30.0,
        })
    }

    /// A request's response; events met on the way are passed over. With no answer the
    /// connection is marked lost and the response is a `no_answer` error.
    async fn call(&mut self, method: &str, params: Value) -> Value {
        let no_answer = |why: String| json!({"error": {"reason": "no_answer", "message": format!("no answer to {method}: {why}")}});
        if let Some(why) = &self.lost {
            return no_answer(format!("the connection was lost earlier ({why})"));
        }
        let id = self.next;
        self.next += 1;
        let req = json!({"type": "request", "id": id, "method": method, "params": params});
        if let Err(e) = self.ws.send(Message::Text(req.to_string())).await {
            let why = format!("the request was not sent: {e}");
            self.lost = Some(why.clone());
            return no_answer(why);
        }
        loop {
            let why = match tokio::time::timeout(Duration::from_secs(1800), self.ws.next()).await {
                Ok(Some(Ok(Message::Text(t)))) => {
                    let v: Value = serde_json::from_str(&t).unwrap_or(Value::Null);
                    if v["type"] == "response" && v["id"] == id {
                        return v;
                    }
                    continue;
                }
                Ok(Some(Ok(Message::Binary(b)))) => {
                    if let Ok(d) = sds_control::codec::decode(&b) {
                        if d.message["type"] == "response" && d.message["id"] == id {
                            return d.message;
                        }
                    }
                    continue;
                }
                Ok(Some(Ok(Message::Close(f)))) => {
                    format!("the service closed the connection ({f:?})")
                }
                Ok(Some(Ok(_))) => continue,
                Ok(Some(Err(e))) => format!("the connection failed: {e}"),
                Ok(None) => "the service closed the connection".to_owned(),
                Err(_) => "nothing in 1800 s".to_owned(),
            };
            self.lost = Some(why.clone());
            return no_answer(why);
        }
    }

    /// A request the row needs: its result, or null with the refusal kept as the row's fault.
    async fn ok(&mut self, method: &str, params: Value) -> Value {
        let r = self.call(method, params).await;
        if let Some(e) = r.get("error") {
            let why = format!("{method} failed: {e}");
            eprintln!("{why}");
            self.fault.get_or_insert(why);
            return Value::Null;
        }
        r["result"].clone()
    }

    /// Take control as `name`, with the last lease if there is one (a lease the service no
    /// longer knows is dropped and the claim made plain); whether control was taken.
    async fn claim(&mut self, name: &str) -> bool {
        let mut params = json!({ "name": name });
        if let Some(l) = &self.lease {
            params["lease"] = json!(l);
            let r = self.call("session.claim", params.clone()).await;
            if r.get("error").is_none() {
                self.claimed(&r["result"]);
                return true;
            }
            params.as_object_mut().map(|m| m.remove("lease"));
        }
        let r = self.ok("session.claim", params).await;
        if r.is_null() {
            return false;
        }
        self.claimed(&r);
        true
    }

    fn claimed(&mut self, r: &Value) {
        self.lease = r["lease"].as_str().map(str::to_owned);
        if let Some(t) = r["timeout_s"].as_f64() {
            self.timeout_s = t;
        }
    }

    /// The run's state object.
    async fn state(&mut self) -> Value {
        unwrap_state(self.ok("mimo_twr.state", json!({})).await)
    }

    /// Wait until the run is in one of `states` (or finished); its state.
    async fn wait(&mut self, states: &[&str], limit: Duration) -> Value {
        let t0 = Instant::now();
        loop {
            let s = self.state().await;
            let now = s["state"].as_str().unwrap_or("");
            if states.contains(&now)
                || now == "finished"
                || t0.elapsed() > limit
                || self.lost.is_some()
            {
                return s;
            }
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
    }

    /// Wait until the first play has been judged (the manual ladder then waits for a verb).
    async fn wait_first_play(&mut self, limit: Duration) -> Value {
        let t0 = Instant::now();
        loop {
            let s = self.state().await;
            if s["plays"]["done"].as_u64().unwrap_or(0) >= 1
                || s["state"] == "finished"
                || t0.elapsed() > limit
                || self.lost.is_some()
            {
                return s;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        }
    }

    /// Wait until the run is mid-play: phase `iterating` (a play on the ladder) or `playing` (a
    /// repeat at full level).
    async fn wait_playing(&mut self, limit: Duration) -> Value {
        let t0 = Instant::now();
        loop {
            let s = self.state().await;
            if s["phase"] == "iterating"
                || s["phase"] == "playing"
                || s["state"] == "finished"
                || t0.elapsed() > limit
                || self.lost.is_some()
            {
                return s;
            }
            tokio::time::sleep(Duration::from_millis(20)).await;
        }
    }
}

/// A method's state, whether it came whole or under `state`.
fn unwrap_state(r: Value) -> Value {
    if r["state"].is_object() {
        r["state"].clone()
    } else {
        r
    }
}

/// Why `cfg` could command a drive past the output limit, if it could: no drives, a drive
/// with no ceiling, or a ceiling over [`OUTPUT_LIMIT_V`].
fn could_pass(cfg: &Value) -> Option<String> {
    let drives: Vec<&Value> = cfg["channels"]
        .as_array()?
        .iter()
        .filter(|c| c["role"] == "drive")
        .collect();
    if drives.is_empty() {
        return Some("no drive rows".into());
    }
    for d in drives {
        match d["ceiling_vpk"].as_f64() {
            Some(c) if c > 0.0 && c <= OUTPUT_LIMIT_V => {}
            c => {
                return Some(format!(
                    "drive {}: ceiling {c:?} V (an explicit ceiling at most {OUTPUT_LIMIT_V} V)",
                    d["channel"]
                ))
            }
        }
    }
    None
}

/// Band-limited random, a sum of sines at random phases over [`BAND_HZ`], faded in and out so
/// it starts and ends at rest, at [`REFERENCE_RMS`].
fn random(fs: f64, frames: usize, seed: u64) -> Vec<f64> {
    let mut st = seed.max(1);
    let mut next = move || {
        st ^= st << 13;
        st ^= st >> 7;
        st ^= st << 17;
        (st >> 11) as f64 / (1u64 << 53) as f64
    };
    let (lo, hi) = BAND_HZ;
    let tones: Vec<(f64, f64)> = (0..160)
        .map(|k| {
            (
                lo + (hi - lo) * (k as f64 + 0.5) / 160.0,
                std::f64::consts::TAU * next(),
            )
        })
        .collect();
    let mut x: Vec<f64> = (0..frames)
        .map(|i| {
            let t = i as f64 / fs;
            tones
                .iter()
                .map(|(f, p)| (std::f64::consts::TAU * f * t + p).sin())
                .sum()
        })
        .collect();
    let fade = (0.05 * fs) as usize;
    for i in 0..fade {
        let w = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
        x[i] *= w;
        x[frames - 1 - i] *= w;
    }
    x[0] = 0.0;
    x[frames - 1] = 0.0;
    let m = x.iter().sum::<f64>() / frames as f64;
    let r = (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / frames as f64).sqrt();
    x.iter().map(|v| (v - m) * REFERENCE_RMS / r).collect()
}

/// The reference set, one column per control, written at `fs` into `dir`; imported, its SHA.
/// With `tone_v` above 0, control 4's column also carries a tone of that amplitude at
/// [`W5_TONE_HZ`] from the section's middle to its end (W5a).
async fn reference(c: &mut Client, dir: &Path, fs: f64, tone_v: f64) -> Option<String> {
    let frames = (SECTION_S * fs).round() as usize;
    let mut cols: Vec<(String, Vec<f64>)> = (0..4)
        .map(|k| (format!("c{k}"), random(fs, frames, 11 + 7919 * k as u64)))
        .collect();
    if tone_v > 0.0 {
        let half = frames / 2;
        for (i, v) in cols[3].1.iter_mut().enumerate().skip(half) {
            *v += tone_v * (std::f64::consts::TAU * W5_TONE_HZ * (i - half) as f64 / fs).sin();
        }
        let last = frames - 1;
        cols[3].1[last] = 0.0;
    }
    let refs: Vec<(&str, &str, &[f64])> = cols
        .iter()
        .map(|(n, v)| (n.as_str(), "V", v.as_slice()))
        .collect();
    let _ = std::fs::remove_dir_all(dir);
    sds_control::mimo_twr::reference::write(dir, fs, &refs).expect("the reference is written");
    let r = c
        .ok(
            "mimo_twr.reference.import",
            json!({"path": dir.display().to_string()}),
        )
        .await;
    r["reference"]["sha256"].as_str().map(str::to_owned)
}

/// The base configuration: controls 1 to 4, drives 5 to 8 each at the output limit.
fn base(fs: f64, sha: &str) -> Value {
    let mut channels: Vec<Value> = (1..=4)
        .map(|k| json!({"channel": k.to_string(), "role": "control"}))
        .collect();
    channels.extend((5..=8).map(|k| {
        json!({"channel": k.to_string(), "role": "drive",
                                "ceiling_vpk": OUTPUT_LIMIT_V})
    }));
    json!({
        "title": "Bench Row",
        "fs_hz": fs,
        "channels": channels,
        "reference": {"sha256": sha, "columns": (0..4).map(|k| json!({
            "column": format!("c{k}"), "channel": (k + 1).to_string()})).collect::<Vec<_>>()},
        "conditioning": {"remove_mean": true, "highpass_hz": 5.0, "fix_ends": true,
                         "lead_in_s": 0.25, "lead_out_s": 0.25},
        "identification": {"max_drive_vrms": ID_DRIVE_VRMS},
        "ladder": {"rungs_db": [-6, 0]},
        "limits": {"max_peak_rise_db": 6.0, "first_drive_ratio": 2.0},
        "band_hz": [BAND_HZ.0, BAND_HZ.1],
        "operator": "Bench", "article": "Loopback", "notes": "",
    })
}

/// The base with input 4 a limit channel of peak bound `peak` (no reference column): controls
/// 1 to 3, drives 5 to 8. The identification takes the rule that excites every drive at one
/// level (`under_reference`, at the first rung): on the jumpers no control needs drive 8, so
/// the default rule, which sets each drive from the law's first drive on the probe's model,
/// leaves drive 8 near zero.
fn limit_row(fs: f64, sha: &str, peak: f64) -> Value {
    let mut cfg = base(fs, sha);
    cfg["identification"]["level_rule"] = json!("under_reference");
    cfg["identification"]["level_db"] = cfg["ladder"]["rungs_db"][0].clone();
    cfg["channels"][3] = json!({"channel": "4", "role": "limit",
                                "limit": {"peak": peak, "running_rms": null, "rms_window_s": 0.1}});
    cfg["reference"]["columns"] = json!([
        {"column": "c0", "channel": "1"}, {"column": "c1", "channel": "2"},
        {"column": "c2", "channel": "3"}, {"column": "c3", "channel": null}]);
    cfg
}

/// One stream of a run folder: its side file and its samples, frame-interleaved.
struct Stream {
    side: Value,
    n: usize,
    data: Vec<f32>,
}

impl Stream {
    fn read(folder: &Path, name: &str) -> Option<Stream> {
        let dir = folder.join("streams").join(name);
        let side: Value =
            serde_json::from_slice(&std::fs::read(dir.join("stream.json")).ok()?).ok()?;
        let n = side["channels"].as_array()?.len();
        let bytes = std::fs::read(dir.join("telemetry.f32")).ok()?;
        let data = bytes
            .as_chunks::<4>()
            .0
            .iter()
            .map(|b| f32::from_le_bytes(*b))
            .collect();
        Some(Stream { side, n, data })
    }

    /// The shots of the plays (not the identification's), in order.
    fn plays(&self) -> Vec<Value> {
        self.side["shots"]
            .as_array()
            .map(|v| {
                v.iter()
                    .filter(|s| s["what"] != "identification")
                    .cloned()
                    .collect()
            })
            .unwrap_or_default()
    }

    /// Channel `ch` (slot) over `shot`'s frames.
    fn column(&self, shot: &Value, ch: usize) -> Vec<f64> {
        let first = shot["first_frame"].as_u64().unwrap_or(0) as usize;
        let frames = shot["frames"].as_u64().unwrap_or(0) as usize;
        (first..first + frames)
            .filter_map(|f| self.data.get(f * self.n + ch).map(|v| *v as f64))
            .collect()
    }

    fn peak(&self) -> f64 {
        self.data.iter().fold(0.0f64, |m, v| m.max(v.abs() as f64))
    }
}

/// The lag of `y` behind `x`, frames (0 to `max`), by the largest cross-correlation, and the
/// gain at that lag (rms of `y` over rms of `x`'s overlapping span).
fn lag_and_gain(x: &[f64], y: &[f64], max: usize) -> (usize, f64) {
    let n = x.len().min(y.len());
    let mut best = (0, f64::NEG_INFINITY);
    for l in 0..=max.min(n / 2) {
        let s: f64 = (0..n - l).map(|i| x[i] * y[i + l]).sum();
        if s > best.1 {
            best = (l, s);
        }
    }
    let l = best.0;
    let ex: f64 = (0..n - l).map(|i| x[i] * x[i]).sum();
    let ey: f64 = (0..n - l).map(|i| y[i + l] * y[i + l]).sum();
    (l, if ex > 0.0 { (ey / ex).sqrt() } else { f64::NAN })
}

struct Bench {
    c: Client,
    url: String,
    rehearse: bool,
    network: bool,
    fs: f64,
    sha: String,
    out: Option<PathBuf>,
    rows: Vec<Value>,
    last_folder: Option<PathBuf>,
    stop_bound: [usize; 4],
    stopped_at_fault: bool,
    /// The last configuration's derived values (its grid: `record_len`, the section).
    derived: Value,
}

impl Bench {
    /// State the row's requirement before it runs.
    fn require(&self, id: &str, what: &str) {
        println!("{id:<4} requires: {what}");
    }

    /// The row's result; on NI the first failure stops the bench. A request the row needed that
    /// was refused or had no answer fails the row, its reason in the detail.
    async fn row(&mut self, id: &str, what: &str, ok: bool, detail: String, end: &Value) {
        let (ok, detail) = match self.c.fault.take().or_else(|| self.c.lost.clone()) {
            Some(why) => (false, format!("{detail}; the service: {why}")),
            None => (ok, detail),
        };
        println!("{id:<4} {:<4} {detail}", if ok { "PASS" } else { "FAIL" });
        let body = json!({"row": id, "requirement": what, "pass": ok, "detail": detail,
                          "rate_hz": self.fs, "end": end});
        if let Some(dir) = &self.out {
            let written = std::fs::create_dir_all(dir).and_then(|()| {
                std::fs::write(
                    dir.join(format!("{id}.json")),
                    serde_json::to_vec_pretty(&body).unwrap_or_default(),
                )
            });
            if let Err(e) = written {
                eprintln!("{id}: the row's file was not written: {e}");
            }
        }
        self.rows.push(body);
        if !ok {
            self.zero().await;
            if !self.rehearse {
                self.stopped_at_fault = true;
            }
        }
    }

    /// Abort any live run: the station tapers every output to zero. A lost connection is made
    /// again first and takes its seat back by its lease.
    async fn zero(&mut self) {
        if let Some(why) = self.c.lost.clone() {
            match Client::connect(&self.url).await {
                Ok(mut n) => {
                    n.lease = self.c.lease.clone();
                    let back = n.claim("MIMO TWR bench").await;
                    n.fault = None;
                    eprintln!(
                        "the connection was lost ({why}); connected again{}",
                        if back {
                            " and in control"
                        } else {
                            ", not in control: the service's orphan clock safe-stops a live \
                             run at its timeout"
                        }
                    );
                    self.c = n;
                }
                Err(e) => eprintln!(
                    "the connection was lost ({why}) and could not be made again ({e}): the \
                     service's orphan clock safe-stops a live run at its timeout"
                ),
            }
        }
        let s = self.c.state().await;
        if ["armed", "running", "held", "review", "stopping"]
            .contains(&s["state"].as_str().unwrap_or(""))
        {
            let _ = self.c.call("mimo_twr.abort", json!({})).await;
            self.c.wait(&["finished"], Duration::from_secs(60)).await;
        }
    }

    /// Configure `cfg` after the bench's drive check (on NI a configuration that could pass the
    /// output limit ends the driver before it is sent); the refusal, if any.
    async fn configure(&mut self, cfg: &Value) -> Option<Value> {
        if let Some(why) = could_pass(cfg) {
            if !self.rehearse {
                eprintln!("refused: a row's configuration could pass {OUTPUT_LIMIT_V} V: {why}");
                self.zero().await;
                std::process::exit(2);
            }
            return Some(json!({"reason": "bench_drive_check", "message": why}));
        }
        let r = self
            .c
            .call("mimo_twr.configure", json!({"config": cfg}))
            .await;
        self.derived = r["result"]["derived"].clone();
        r.get("error").cloned()
    }

    /// Configure, start, answer a hold by judging the reachable reference, proceed; the
    /// finished state, or `{"refused"}`.
    async fn run(&mut self, cfg: &Value) -> Value {
        self.last_folder = None;
        if let Some(e) = self.configure(cfg).await {
            return json!({"refused": e});
        }
        let r = self.c.call("mimo_twr.start", json!({})).await;
        if let Some(e) = r.get("error") {
            return json!({"refused": e});
        }
        let s = self
            .c
            .wait(&["review", "held"], Duration::from_secs(600))
            .await;
        if s["state"] == "held" {
            let answers: Vec<Value> = s["prediction"]["controls"]
                .as_array()
                .map(|v| {
                    v.iter()
                        .filter(|c| c["held"] == true)
                        .map(|c| json!({"channel": c["channel"], "choice": "judge_reachable"}))
                        .collect()
                })
                .unwrap_or_default();
            self.c
                .call("mimo_twr.resolve_hold", json!({"answers": answers}))
                .await;
            self.c.wait(&["review"], Duration::from_secs(60)).await;
        }
        let s = self.c.state().await;
        if s["state"] == "review" {
            let r = self.c.call("mimo_twr.proceed", json!({})).await;
            if let Some(e) = r.get("error") {
                let held = self.c.state().await;
                self.zero().await;
                let end = self.c.state().await;
                self.finish(&end).await;
                return json!({"refused": e, "state": held, "end": end["end"]});
            }
        }
        let end = self.c.wait(&["finished"], Duration::from_secs(1800)).await;
        self.finish(&end).await;
        end
    }

    /// Keep the finished run's folder once its record is complete.
    async fn finish(&mut self, end: &Value) {
        if let Some(f) = end["record"]["folder"].as_str() {
            let f = PathBuf::from(f);
            for _ in 0..400 {
                let done = std::fs::read(f.join("run.json"))
                    .ok()
                    .and_then(|b| serde_json::from_slice::<Value>(&b).ok())
                    .is_some_and(|v| v["complete"] == true);
                if done {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
            self.last_folder = Some(f);
        }
    }

    async fn plays(&mut self) -> Vec<Value> {
        self.c.ok("mimo_twr.plays", json!({})).await["plays"]
            .as_array()
            .cloned()
            .unwrap_or_default()
    }

    /// The largest drive any play of the last run played, V peak: the rows' `drive_vpk` and the
    /// drive stream's own peak, the larger.
    async fn largest_drive(&mut self) -> f64 {
        let rows = self.plays().await;
        let from_rows = rows
            .iter()
            .flat_map(|r| r["drive_vpk"].as_array().cloned().unwrap_or_default())
            .filter_map(|v| v.as_f64())
            .fold(0.0, f64::max);
        let from_stream = self
            .last_folder
            .as_deref()
            .and_then(|f| Stream::read(f, "drives"))
            .map(|s| s.peak())
            .unwrap_or(0.0);
        from_rows.max(from_stream)
    }

    /// A row's result, failed as well when its run drove past the output limit.
    async fn judged(&mut self, id: &str, what: &str, ok: bool, detail: String, end: &Value) {
        let peak = self.largest_drive().await;
        let under = peak <= OUTPUT_LIMIT_V + 1e-9;
        self.row(
            id,
            what,
            ok && under,
            format!("{detail}; largest drive {peak:.4} V (limit {OUTPUT_LIMIT_V} V)"),
            end,
        )
        .await;
    }
}

fn outcome(end: &Value) -> String {
    if let Some(e) = end.get("refused") {
        return format!("refused {}", e["reason"]);
    }
    end["end"]["outcome"]
        .as_str()
        .unwrap_or("not ended")
        .to_owned()
}

fn trip(end: &Value) -> String {
    end["end"]["trip"]["kind"]
        .as_str()
        .unwrap_or("none")
        .to_owned()
}

fn law_file(name: &str) -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    exe.ancestors()
        .map(|d| {
            d.join("wasm32-wasip2")
                .join("release")
                .join(format!("{name}.wasm"))
        })
        .find(|p| p.is_file())
}

/// W1: the record's timing and the alignment between channels.
async fn w1(b: &mut Bench) {
    let what = "the run completes; every play's shot holds the play's frames; the end's time is \
                the station's frames over the stated rate within 1 ms; on the jumpers each \
                input follows its own drive at one lag, the lags within 1 frame of each other \
                and each gain within 2 percent of 1";
    b.require("W1", what);
    let cfg = base(b.fs, &b.sha);
    let end = b.run(&cfg).await;
    let rows = b.plays().await;
    let Some(folder) = b.last_folder.clone() else {
        b.row(
            "W1",
            what,
            false,
            format!("{}; no run folder", outcome(&end)),
            &end,
        )
        .await;
        return;
    };
    let ended: Value = std::fs::read(folder.join("end.json"))
        .ok()
        .and_then(|v| serde_json::from_slice(&v).ok())
        .unwrap_or(Value::Null);
    let at = ended["end"]["at_s"].as_f64().unwrap_or(f64::NAN);
    let on_station = ended["station_frames"].as_f64().unwrap_or(f64::NAN) / b.fs;
    let (ins, drv) = (
        Stream::read(&folder, "inputs"),
        Stream::read(&folder, "drives"),
    );
    let (Some(ins), Some(drv)) = (ins, drv) else {
        b.row(
            "W1",
            what,
            false,
            "the streams are not in the run folder".into(),
            &end,
        )
        .await;
        return;
    };
    let shots = ins.plays();
    let frames_ok = shots.len() == rows.len()
        && shots.iter().zip(&rows).all(|(s, r)| {
            s["frames"].as_u64().unwrap_or(0) >= r["frames"].as_u64().unwrap_or(u64::MAX)
        });
    let Some(last) = shots.last().cloned() else {
        b.row("W1", what, false, "no play was recorded".into(), &end)
            .await;
        return;
    };
    let max_lag = (0.05 * b.fs) as usize;
    let pairs: Vec<(usize, f64)> = (0..4)
        .map(|k| lag_and_gain(&drv.column(&last, k), &ins.column(&last, k), max_lag))
        .collect();
    let lags: Vec<usize> = pairs.iter().map(|p| p.0).collect();
    let spread = lags.iter().max().unwrap_or(&0) - lags.iter().min().unwrap_or(&0);
    let gains_ok = pairs.iter().all(|p| (p.1 - 1.0).abs() <= 0.02);
    let timing_ok = outcome(&end) == "completed" && frames_ok && (at - on_station).abs() < 1e-3;
    let judged_alignment = !b.rehearse && !b.network;
    let ok = timing_ok && (!judged_alignment || (spread <= 1 && gains_ok));
    let detail = format!(
        "{}; rate {} Hz; {} plays, shot frames hold the plays: {frames_ok}; end {at:.4} s, \
         {on_station:.4} s on the station; lags {lags:?} frames (spread {spread}), gains [{}]{}",
        outcome(&end),
        b.fs,
        rows.len(),
        pairs
            .iter()
            .map(|p| format!("{:.4}", p.1))
            .collect::<Vec<_>>()
            .join(", "),
        if judged_alignment {
            ""
        } else {
            " (alignment reported, judged on the jumpers only)"
        }
    );
    b.judged("W1", what, ok, detail, &end).await;
}

/// W2: the ladder: -12, -6 and 0 dB in the automatic mode.
async fn w2(b: &mut Bench) {
    let what = "the automatic ladder plays at -12, -6 and 0 dB in order and completes with a \
                full-level pass";
    b.require("W2", what);
    let mut cfg = base(b.fs, &b.sha);
    cfg["ladder"]["rungs_db"] = json!([-12, -6, 0]);
    let end = b.run(&cfg).await;
    let rows = b.plays().await;
    let mut seen: Vec<f64> = Vec::new();
    for r in &rows {
        if let Some(l) = r["rung_db"].as_f64() {
            if seen.last() != Some(&l) {
                seen.push(l);
            }
        }
    }
    let last_pass = rows
        .last()
        .is_some_and(|r| r["rung_db"] == 0 && r["verdict"]["passed"] == true);
    let worst = rows
        .last()
        .and_then(|r| r["verdict"]["global_rms_error_pct"].as_f64())
        .unwrap_or(f64::NAN);
    b.judged(
        "W2",
        what,
        outcome(&end) == "completed" && seen == [-12.0, -6.0, 0.0] && last_pass,
        format!(
            "{}; rungs played {seen:?}, {} plays, the last play's error {worst:.2} %",
            outcome(&end),
            rows.len()
        ),
        &end,
    )
    .await;
}

/// W3: the drive ceilings: a reference the ceilings cannot reach is refused before it plays.
async fn w3(b: &mut Bench) {
    let what = "every drive has an explicit ceiling at the output limit (checked before any row); \
                with ceilings of 0.02 V a reference that needs more is refused at proceed \
                (drive_vpk) or ends on the ceiling, and no drive passes 0.02 V";
    b.require("W3", what);
    let mut cfg = base(b.fs, &b.sha);
    for ch in cfg["channels"].as_array_mut().unwrap() {
        if ch["role"] == "drive" {
            ch["ceiling_vpk"] = json!(W3_CEILING_V);
        }
    }
    let end = b.run(&cfg).await;
    let refused = end["refused"]["reason"].as_str().unwrap_or("");
    let why = if refused.is_empty() {
        trip(&end)
    } else {
        refused.to_owned()
    };
    let peak = b.largest_drive().await;
    b.row(
        "W3",
        what,
        (refused == "drive_vpk" || trip(&end) == "drive_vpk") && peak <= W3_CEILING_V + 1e-9,
        format!(
            "{} ({why}); largest drive {peak:.4} V against {W3_CEILING_V} V ceilings",
            outcome(&end)
        ),
        &end,
    )
    .await;
}

/// W4: each guard trips: the envelope, a limit channel, the peak-rise cap, the first-drive
/// ratio.
async fn w4(b: &mut Bench) {
    let what = "the envelope's abort band ends the run (envelope, naming a control, at a frame)";
    b.require("W4a", what);
    let mut cfg = base(b.fs, &b.sha);
    cfg["tolerances"] = json!({"envelope_alarm_frac": 0.001, "envelope_abort_frac": 0.002});
    let end = b.run(&cfg).await;
    let t = &end["end"]["trip"];
    b.judged(
        "W4a",
        what,
        outcome(&end) == "aborted" && t["kind"] == "envelope" && t["at_frame"].is_u64(),
        format!(
            "{}; trip {} on {} at frame {} ({} over {})",
            outcome(&end),
            t["kind"],
            t["channel"],
            t["at_frame"],
            t["value"],
            t["bound"]
        ),
        &end,
    )
    .await;
    if b.stopped_at_fault {
        return;
    }
    let what = format!(
        "a limit channel (input 4, peak bound {W4B_LIMIT_PEAK}) ends the run (limit_peak, \
         naming channel 4): the identification excites every drive at one level, the first \
         rung's, so on the jumpers input 4 reads drive 8 at about 0.045 V peak while the noise \
         floor is about 0.0007"
    );
    let what = what.as_str();
    b.require("W4b", what);
    let end = b.run(&limit_row(b.fs, &b.sha, W4B_LIMIT_PEAK)).await;
    let t = &end["end"]["trip"];
    b.judged(
        "W4b",
        what,
        outcome(&end) == "aborted" && t["kind"] == "limit_peak" && t["channel"] == "4",
        format!(
            "{}; trip {} on {} ({} over {})",
            outcome(&end),
            t["kind"],
            t["channel"],
            t["value"],
            t["bound"]
        ),
        &end,
    )
    .await;
    if b.stopped_at_fault {
        return;
    }
    let what = "a peak-rise cap of 0.01 dB limits a correction (a play marked limited) and no \
                drive passes the output limit";
    b.require("W4c", what);
    let mut cfg = base(b.fs, &b.sha);
    cfg["limits"]["max_peak_rise_db"] = json!(W4C_RISE_DB);
    cfg["ladder"]["rungs_db"] = json!([-12, -9, -6, -3, 0]);
    let end = b.run(&cfg).await;
    let rows = b.plays().await;
    let limited = rows.iter().filter(|r| r["limited"] == true).count();
    b.judged(
        "W4c",
        what,
        limited > 0,
        format!(
            "{}; {limited} of {} plays limited by a guard",
            outcome(&end),
            rows.len()
        ),
        &end,
    )
    .await;
    if b.stopped_at_fault {
        return;
    }
    let what = "a first-drive ratio of 0.1 refuses the seed drive: nothing plays at test level \
                and the run ends on the law's misses (law_fault)";
    b.require("W4d", what);
    let mut cfg = base(b.fs, &b.sha);
    cfg["limits"]["first_drive_ratio"] = json!(0.1);
    let end = b.run(&cfg).await;
    let rows = b.plays().await;
    let played = rows
        .iter()
        .filter(|r| !r["drive_vpk"].as_array().is_none_or(|v| v.is_empty()))
        .count();
    let ended = outcome(&end);
    b.judged(
        "W4d",
        what,
        ended == "law_fault" || ended.starts_with("refused"),
        format!(
            "{ended}; {} plays recorded, {played} with a drive; {}",
            rows.len(),
            end["end"]["message"]
        ),
        &end,
    )
    .await;
}

/// W5: stop and abort mid-play, and the trip's latency against the stop bound.
async fn w5(b: &mut Bench) {
    let [a, bk, q, r] = b.stop_bound;
    let bound = a * bk - 1 + q + r;
    let what = format!(
        "the envelope trips mid-record with the drive off zero: control 4's reference carries a \
         {W5_TONE_V} tone at {W5_TONE_HZ} Hz, over the band so no drive plays it, from the \
         section's middle; with an abort band of {W5_ABORT_FRAC} of its peak (half the tone), \
         one point out in a row tripping, the default (the tone is out of the band for about two \
         samples a cycle, never 8 in a row), the first play ends envelope on control 4 within the record's middle 80 percent, drive \
         8 at least {W5_DRIVE_MIN_V} V peak in the block before the trip; the record past the \
         trip's frame, and the inputs' return to zero where the record holds it, less the lag, \
         at most A x B - 1 + Q + R = {a} x {bk} - 1 + {q} + {r} = {bound} frames"
    );
    b.require("W5a", &what);
    if 2.0 * W5_TONE_HZ >= b.fs {
        let why = format!(
            "the tone {W5_TONE_HZ} Hz is not under half the rate {} Hz",
            b.fs
        );
        b.row("W5a", &what, false, why, &Value::Null).await;
        return;
    }
    let dir = std::env::temp_dir().join(format!("mtwr-bench-ref-w5-{}", std::process::id()));
    let sha = reference(&mut b.c, &dir, b.fs, W5_TONE_V).await;
    let _ = std::fs::remove_dir_all(&dir);
    let Some(sha) = sha else {
        let why = "the reference with the tone was not imported".to_owned();
        b.row("W5a", &what, false, why, &Value::Null).await;
        return;
    };
    let mut cfg = base(b.fs, &sha);
    cfg["tolerances"] = json!({"gate_pct": W5_GATE_PCT,
                               "envelope_alarm_frac": W5_ABORT_FRAC / 2.0,
                               "envelope_abort_frac": W5_ABORT_FRAC,
                               "envelope_points_out": 1});
    let end = b.run(&cfg).await;
    let t = end["end"]["trip"].clone();
    let n = b.derived["grid"]["record_len"].as_u64().unwrap_or(0) as usize;
    let k = t["at_frame"].as_u64();
    let measured = (|| {
        let folder = b.last_folder.clone()?;
        let ins = Stream::read(&folder, "inputs")?;
        let drv = Stream::read(&folder, "drives")?;
        let shot = ins.side["shots"].as_array()?.last()?.clone();
        let pre = shot["pre_frames"].as_u64()? as usize;
        let k = k? as usize;
        let lag = shot["lag_frames"]
            .as_u64()
            .map(|v| v as usize)
            .unwrap_or_else(|| {
                lag_and_gain(
                    &drv.column(&shot, 3),
                    &ins.column(&shot, 3),
                    (0.05 * b.fs) as usize,
                )
                .0
            });
        let last_on = (0..4)
            .filter_map(|ch| {
                ins.column(&shot, ch)
                    .iter()
                    .rposition(|v| v.abs() > ZERO_UNITS)
            })
            .max()?;
        let held = shot["frames"].as_u64()? as usize;
        let trip_at = pre + k;
        let d8 = drv.column(&shot, 3);
        let drive = d8
            .get(trip_at.saturating_sub(bk)..=trip_at.min(d8.len().saturating_sub(1)))
            .map(|w| w.iter().fold(0.0f64, |m, v| m.max(v.abs())))
            .unwrap_or(f64::NAN);
        let recorded = held.saturating_sub(lag) as i64 - trip_at as i64;
        let to_zero = last_on.saturating_sub(lag) as i64 - trip_at as i64;
        Some((k, recorded, to_zero, lag, last_on + 1 < held, drive))
    })();
    let ms = |n: i64| n as f64 * 1000.0 / b.fs;
    let (ok, words) = match measured {
        Some((k, recorded, to_zero, lag, inside, drive)) => {
            let at = if n > 0 { k as f64 / n as f64 } else { f64::NAN };
            (
                outcome(&end) == "aborted"
                    && trip(&end) == "envelope"
                    && t["channel"] == "4"
                    && (0.1..=0.9).contains(&at)
                    && drive >= W5_DRIVE_MIN_V
                    && recorded <= bound as i64
                    && (!inside || to_zero <= bound as i64),
                format!(
                    "on {} at frame {k} of {n} ({:.1} percent of the record), {} over {}; drive \
                     8 at {drive:.4} V peak in the block before the trip; the record runs \
                     {recorded} frames ({:.2} ms) past the trip, lag {lag} frames; {}",
                    t["channel"],
                    100.0 * at,
                    t["value"],
                    t["bound"],
                    ms(recorded),
                    if inside {
                        format!(
                            "every input at zero {to_zero} frames ({:.2} ms) after the trip",
                            ms(to_zero)
                        )
                    } else {
                        "the record ends before the inputs reach zero: the station's taper (R) \
                         comes after the capture and is seen only on a scope on AO3"
                            .to_owned()
                    }
                ),
            )
        }
        None => (
            false,
            "the trip's frame or the shot could not be read".into(),
        ),
    };
    b.judged(
        "W5a",
        &what,
        ok,
        format!("{}; trip {}; {words}", outcome(&end), trip(&end)),
        &end,
    )
    .await;
    for (id, verb, want) in [
        ("W5b", "mimo_twr.stop", "operator_stop"),
        ("W5c", "mimo_twr.abort", "operator_abort"),
    ] {
        if b.stopped_at_fault {
            return;
        }
        let what = format!(
            "{verb} sent mid-play ends the run {want}, every input back at zero, and nothing \
             plays after (on the simulator, which runs faster than real time, it is sent \
             between plays of the manual ladder)"
        );
        b.require(id, &what);
        let mut cfg = base(b.fs, &b.sha);
        cfg["ladder"]["rungs_db"] = json!([-12, -6, 0]);
        if b.rehearse {
            cfg["ladder"]["mode"] = json!("manual");
        }
        if let Some(e) = b.configure(&cfg).await {
            b.row(
                id,
                &what,
                false,
                format!("configure refused: {e}"),
                &Value::Null,
            )
            .await;
            continue;
        }
        b.c.ok("mimo_twr.start", json!({})).await;
        let s =
            b.c.wait(&["review", "held"], Duration::from_secs(600))
                .await;
        if s["state"] != "review" {
            b.row(
                id,
                &what,
                false,
                format!("not in review: {}", s["state"]),
                &s,
            )
            .await;
            continue;
        }
        b.c.ok("mimo_twr.proceed", json!({})).await;
        if b.rehearse {
            b.c.wait_first_play(Duration::from_secs(120)).await;
        } else {
            b.c.wait_playing(Duration::from_secs(120)).await;
            tokio::time::sleep(Duration::from_millis(300)).await;
        }
        let t0 = Instant::now();
        b.c.ok(verb, json!({})).await;
        let end = b.c.wait(&["finished"], Duration::from_secs(120)).await;
        let ms = t0.elapsed().as_secs_f64() * 1000.0;
        b.finish(&end).await;
        let n = b.plays().await.len();
        // A moment later, the connection polled meanwhile.
        for _ in 0..15 {
            b.c.state().await;
            tokio::time::sleep(Duration::from_millis(100)).await;
        }
        let after = b.plays().await.len();
        let tail = b
            .last_folder
            .as_deref()
            .and_then(|f| Stream::read(f, "inputs"))
            .map(|s| {
                let n = s.data.len() / s.n.max(1);
                let from = n.saturating_sub((0.01 * b.fs) as usize);
                (from * s.n..s.data.len())
                    .map(|i| s.data[i].abs() as f64)
                    .fold(0.0, f64::max)
            })
            .unwrap_or(f64::NAN);
        b.judged(
            id,
            &what,
            outcome(&end) == want && n == after && tail <= ZERO_UNITS,
            format!(
                "{}; finished {ms:.0} ms after the request (wall clock); the last 10 ms of the \
                 inputs peak {tail:.4}; {n} plays, {after} a moment later",
                outcome(&end)
            ),
            &end,
        )
        .await;
    }
}

/// W6: the controller drops mid-play; nobody takes control; the run ends in the safe stop.
///
/// The bench's own controlling connection is the one that drops (no goodbye): a new
/// connection observes first, polling, so no connection is ever idle long enough for the
/// service's heartbeat to close it. When the controller leaves, the service lets the play in
/// progress end and holds the next; at the session's timeout its orphan clock safe-stops the
/// held run. The run is set to repeat at full level for twice the timeout, so it cannot end by
/// itself before the timeout.
async fn w6(b: &mut Bench) {
    let timeout = b.c.timeout_s;
    let what = format!(
        "the controlling connection drops mid-play without a goodbye (between plays of the \
         manual ladder on the simulator); the run, set to repeat at full level for {:.0} s, \
         starts at most the play in progress after the drop; nobody takes control within the \
         session's timeout ({timeout:.0} s); the run ends safe_stop (orphan) no sooner than \
         the timeout after the drop, the inputs' last 10 ms at zero",
        2.0 * timeout
    );
    b.require("W6", &what);
    let mut cfg = base(b.fs, &b.sha);
    cfg["ladder"]["rungs_db"] = json!([-12, -6, 0]);
    cfg["ladder"]["repeats"] = json!({"kind": "duration", "duration_s": 2.0 * timeout});
    if b.rehearse {
        cfg["ladder"]["mode"] = json!("manual");
    }
    if let Some(e) = b.configure(&cfg).await {
        b.row(
            "W6",
            &what,
            false,
            format!("configure refused: {e}"),
            &Value::Null,
        )
        .await;
        return;
    }
    b.c.ok("mimo_twr.start", json!({})).await;
    let s =
        b.c.wait(&["review", "held"], Duration::from_secs(600))
            .await;
    if s["state"] != "review" {
        b.row(
            "W6",
            &what,
            false,
            format!("not in review: {}", s["state"]),
            &s,
        )
        .await;
        return;
    }
    b.c.ok("mimo_twr.proceed", json!({})).await;
    let at_drop = if b.rehearse {
        b.c.wait_first_play(Duration::from_secs(120)).await
    } else {
        b.c.wait_playing(Duration::from_secs(120)).await
    };
    if at_drop["state"] == "finished" || b.c.lost.is_some() {
        b.row(
            "W6",
            &what,
            false,
            format!(
                "the run was not mid-play to drop: {}",
                outcome(&json!({"end": at_drop["end"]}))
            ),
            &at_drop,
        )
        .await;
        return;
    }
    let done_at_drop = at_drop["plays"]["done"].as_u64().unwrap_or(0) as usize;
    let observer = match Client::connect(&b.url).await {
        Ok(o) => o,
        Err(e) => {
            b.row("W6", &what, false, e, &Value::Null).await;
            return;
        }
    };
    let controller = std::mem::replace(&mut b.c, observer);
    let t0 = Instant::now();
    drop(controller);
    let end =
        b.c.wait(&["finished"], Duration::from_secs_f64(timeout + 60.0))
            .await;
    let s = t0.elapsed().as_secs_f64();
    b.finish(&end).await;
    let after = b.plays().await.len().saturating_sub(done_at_drop);
    let claimed = b.c.claim("MIMO TWR bench").await;
    let tail = b
        .last_folder
        .as_deref()
        .and_then(|f| Stream::read(f, "inputs"))
        .map(|s| {
            let n = s.data.len() / s.n.max(1);
            let from = n.saturating_sub((0.01 * b.fs) as usize);
            (from * s.n..s.data.len())
                .map(|i| s.data[i].abs() as f64)
                .fold(0.0, f64::max)
        })
        .unwrap_or(f64::NAN);
    b.judged(
        "W6",
        &what,
        outcome(&end) == "safe_stop"
            && end["end"]["reason"] == "orphan"
            && s >= timeout - 0.5
            && after <= 1
            && tail <= ZERO_UNITS
            && claimed,
        format!(
            "{} ({}); ended {s:.1} s after the drop (timeout {timeout:.0} s); {done_at_drop} \
             plays done at the drop, {after} after; the last 10 ms of the inputs peak \
             {tail:.4}; control taken back: {claimed}",
            outcome(&end),
            end["end"]["reason"]
        ),
        &end,
    )
    .await;
}

/// W7: the hold against the output buffer's cover, read from the last whole run (W2's).
async fn w7(b: &mut Bench) {
    let what = "a whole run at the stated rate leaves its streams with no dropped frames, no \
                gaps and no fault, every play ended by itself (no station or late end), so the \
                watch's hold never left the output unfed";
    b.require("W7", what);
    let mut cfg = base(b.fs, &b.sha);
    cfg["ladder"]["rungs_db"] = json!([-12, -6, 0]);
    let end = b.run(&cfg).await;
    let ended: Value = b
        .last_folder
        .as_deref()
        .and_then(|f| std::fs::read(f.join("end.json")).ok())
        .and_then(|v| serde_json::from_slice(&v).ok())
        .unwrap_or(Value::Null);
    let st = &ended["streams"];
    let clean = ["inputs", "drives"]
        .iter()
        .all(|k| st[k]["drops"] == 0 && st[k]["gaps"] == 0 && st[k]["fault"].is_null());
    let rows = b.plays().await;
    let station = rows
        .iter()
        .filter(|r| r["trip"]["kind"] == "station")
        .count();
    b.judged(
        "W7",
        what,
        outcome(&end) == "completed" && clean && station == 0,
        format!(
            "{}; inputs {}, drives {}; {} plays, {station} ended by the station",
            outcome(&end),
            st["inputs"],
            st["drives"],
            rows.len()
        ),
        &end,
    )
    .await;
}

/// W8: a law file arms only when checked.
async fn w8(b: &mut Bench) {
    let what = "on NI a law file that has not passed its check is refused at arm \
                (law_not_checked) before anything is driven; its check passes, then it arms and \
                completes (on the simulator, which arms a law file unchecked, the check is run \
                and must pass before it arms)";
    b.require("W8", what);
    let Some(p) = law_file("hertzforge_law_twr_mimo_matrix") else {
        b.row(
            "W8",
            what,
            false,
            "the law file is not built; run scripts/build_laws.sh".into(),
            &Value::Null,
        )
        .await;
        return;
    };
    let id =
        b.c.ok("laws.import", json!({"path": p.display().to_string()}))
            .await["law"]["id"]
            .as_str()
            .unwrap_or_default()
            .to_owned();
    let mut cfg = base(b.fs, &b.sha);
    cfg["law"] = json!({"id": id, "params": {}});
    let mut words = Vec::new();
    let mut ok = true;
    if !b.rehearse {
        if let Some(e) = b.configure(&cfg).await {
            b.row(
                "W8",
                what,
                false,
                format!("configure refused: {e}"),
                &Value::Null,
            )
            .await;
            return;
        }
        let r = b.c.call("mimo_twr.arm", json!({})).await;
        let refused = r["error"]["reason"].as_str().unwrap_or("").to_owned();
        let plays = b.plays().await.len();
        words.push(format!(
            "unchecked arm: {}; {plays} plays",
            if refused.is_empty() {
                "armed".into()
            } else {
                refused.clone()
            }
        ));
        ok &= refused == "law_not_checked" && plays == 0;
        b.zero().await;
        let _ = b.c.call("mimo_twr.clear", json!({})).await;
    }
    let r = b.c.call("laws.check", json!({"id": id})).await;
    match r.get("error") {
        Some(e) => {
            words.push(format!("laws.check refused: {}", e["reason"]));
            ok = false;
        }
        None if r["result"]["report"]["passed"] == true => words.push("checked, passed".into()),
        None => {
            words.push("checked, did not pass".into());
            ok = false;
        }
    }
    let end = if ok { b.run(&cfg).await } else { Value::Null };
    if ok {
        words.push(format!("run: {}; law {}", outcome(&end), end["law"]["id"]));
        ok = outcome(&end) == "completed" && end["law"]["id"] == id.as_str();
    }
    b.judged("W8", what, ok, words.join("; "), &end).await;
}

/// W9: the run record and its conversion.
async fn w9(b: &mut Bench, python: &str) {
    let what = "the last run's folder is complete (run.json complete, its source stated) and \
                converts to an analysis project (hertzforge convert-run writes a .hforge)";
    b.require("W9", what);
    let Some(f) = b.last_folder.clone() else {
        b.row("W9", what, false, "no run folder".into(), &Value::Null)
            .await;
        return;
    };
    let run: Value = std::fs::read(f.join("run.json"))
        .ok()
        .and_then(|v| serde_json::from_slice(&v).ok())
        .unwrap_or(Value::Null);
    // The conversion runs on its own thread while the connection is polled, so the service's
    // heartbeat does not close it however long the conversion takes.
    let (py, folder) = (python.to_owned(), f.clone());
    let job = std::thread::spawn(move || {
        std::process::Command::new(py)
            .args(["-m", "hertzforge", "convert-run"])
            .arg(&folder)
            .output()
    });
    while !job.is_finished() {
        b.c.state().await;
        tokio::time::sleep(Duration::from_millis(500)).await;
    }
    let out = job
        .join()
        .unwrap_or_else(|_| Err(std::io::Error::other("the conversion's thread failed")));
    let (converted, words) = match out {
        Ok(o) => (
            o.status.success(),
            String::from_utf8_lossy(if o.status.success() {
                &o.stdout
            } else {
                &o.stderr
            })
            .lines()
            .last()
            .unwrap_or("")
            .to_owned(),
        ),
        Err(e) => (false, e.to_string()),
    };
    let hforge = std::fs::read_dir(&f)
        .map(|d| {
            d.filter_map(|e| e.ok())
                .any(|e| e.path().extension().is_some_and(|x| x == "hforge"))
        })
        .unwrap_or(false);
    b.row(
        "W9",
        what,
        run["complete"] == true && converted && hforge,
        format!(
            "{}: complete {}, source {}; {words}",
            f.display(),
            run["complete"],
            run["source"]
        ),
        &Value::Null,
    )
    .await;
}

#[tokio::main]
async fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let flag = |k: &str| {
        args.iter()
            .position(|a| a == k)
            .and_then(|i| args.get(i + 1))
            .cloned()
    };
    let rehearse = args.iter().any(|a| a == "--rehearse");
    let network = args.iter().any(|a| a == "--network");
    let python = flag("--python").unwrap_or_else(|| "python3".into());
    let only: Option<Vec<String>> = flag("--rows").map(|s| {
        s.split(',')
            .map(|r| r.trim().to_uppercase())
            .filter(|r| !r.is_empty())
            .collect()
    });
    let wanted = |id: &str| only.as_ref().is_none_or(|v| v.iter().any(|r| r == id));
    let fs: f64 = flag("--fs")
        .map(|s| s.parse().expect("--fs <hz>"))
        .unwrap_or(8192.0);
    let stop_bound: [usize; 4] = flag("--stop-bound")
        .map(|s| {
            let v: Vec<usize> = s
                .split(',')
                .map(|x| x.trim().parse().expect("--stop-bound A,B,Q,R"))
                .collect();
            [v[0], v[1], v[2], v[3]]
        })
        .unwrap_or(SIM_STOP_BOUND);
    let out = flag("--out").map(PathBuf::from);
    let (url, data_root) = if rehearse {
        let root = out.clone().map(|o| o.join("runs")).unwrap_or_else(|| {
            std::env::temp_dir().join(format!("mtwr-bench-{}", std::process::id()))
        });
        let opts = ServiceOptions {
            data_root: root.clone(),
            capture_root: Some(root.clone()),
            sim_speed: 0.0,
            timeout: Duration::from_secs(5),
            ..ServiceOptions::default()
        };
        let svc = Service::with_options(opts);
        let listener = tokio::net::TcpListener::bind("127.0.0.1:0").await.unwrap();
        let addr = listener.local_addr().unwrap();
        tokio::spawn(server::serve(listener, svc));
        (format!("ws://{addr}/"), Some(root))
    } else {
        (
            flag("--url").expect("--url ws://... of the control service on the NI station"),
            None,
        )
    };
    let mut c = match Client::connect(&url).await {
        Ok(c) => c,
        Err(e) => {
            eprintln!("refused to start: {e}");
            std::process::exit(2);
        }
    };
    c.claim("MIMO TWR bench").await;
    let mut modules: Option<(String, String)> = None;
    if rehearse {
        c.ok(
            "station.select",
            json!({"kind": "sim", "simulator": {"twr_structure": SIM_STRUCTURE}}),
        )
        .await;
    } else {
        let devices: Vec<String> = flag("--ni")
            .expect("--ni <input module>,<output module>")
            .split(',')
            .map(str::to_owned)
            .collect();
        assert_eq!(
            devices.len(),
            2,
            "--ni names the input module then the output module"
        );
        let station = c
            .ok("station.select", json!({"kind": "ni", "devices": devices}))
            .await;
        println!("station: {station}");
        modules = Some((devices[0].clone(), devices[1].clone()));
    }
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let physical = |i: u32, role: &str| match &modules {
        None => Value::Null,
        Some((_, ao)) if role == "drive" => {
            json!({"device": ao, "channel": format!("ao{}", i - 5)})
        }
        Some((ai, _)) => json!({"device": ai, "channel": format!("ai{}", i - 1)}),
    };
    let row = |i: u32, role: &str| {
        json!({"index": i, "enabled": true, "description": format!("{role} {i}"), "role": role,
               "physical": physical(i, role), "interface": "single_ended", "iepe_bias_v": null,
               "units": "V", "sensitivity_mv_per_eu": 1000,
               "range_max": if role == "drive" { 1 } else { 5 }, "polarity": "positive",
               "control_group": null,
               "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}})
    };
    let rows: Vec<Value> = (1..=4)
        .map(|i| row(i, "control"))
        .chain((5..=8).map(|i| row(i, "drive")))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    let ref_dir = std::env::temp_dir().join(format!("mtwr-bench-ref-{}", std::process::id()));
    let sha = reference(&mut c, &ref_dir, fs, 0.0).await;
    let _ = std::fs::remove_dir_all(&ref_dir);
    // Nothing is driven before here: a refused or unanswered setup ends the driver.
    let sha = match (sha, c.fault.take().or_else(|| c.lost.clone())) {
        (Some(sha), None) => sha,
        (_, why) => {
            eprintln!(
                "refused to start: the station, the table or the reference did not come up: {}",
                why.unwrap_or_else(|| "the reference was not imported".into())
            );
            std::process::exit(2);
        }
    };
    // The base configuration is checked before any row: every drive at an explicit ceiling at
    // most the output limit. Each row's own changes are checked again as it is configured.
    if let Some(why) = could_pass(&base(fs, &sha)) {
        eprintln!("refused to start: the base configuration could pass {OUTPUT_LIMIT_V} V: {why}");
        std::process::exit(2);
    }
    let mut b = Bench {
        c,
        url,
        rehearse,
        network,
        fs,
        sha,
        out: out.clone(),
        rows: Vec::new(),
        last_folder: None,
        stop_bound,
        stopped_at_fault: false,
        derived: Value::Null,
    };
    println!(
        "MIMO TWR bench rows at {fs} Hz, {}; every drive's ceiling {OUTPUT_LIMIT_V} V, every \
         reference {REFERENCE_RMS} rms",
        if rehearse {
            format!("rehearsed on the simulator's {SIM_STRUCTURE}")
        } else if network {
            "on the NI station, the passive network".to_owned()
        } else {
            "on the NI station, the four jumpers".to_owned()
        }
    );
    let order = ["W1", "W2", "W3", "W4", "W5", "W6", "W7", "W8", "W9"];
    let mut not_run = Vec::new();
    for id in order {
        if !wanted(id) {
            continue;
        }
        if b.stopped_at_fault {
            not_run.push(id);
            continue;
        }
        match id {
            "W1" => w1(&mut b).await,
            "W2" => w2(&mut b).await,
            "W3" => w3(&mut b).await,
            "W4" => w4(&mut b).await,
            "W5" => w5(&mut b).await,
            "W6" => w6(&mut b).await,
            "W7" => w7(&mut b).await,
            "W8" => w8(&mut b).await,
            _ => w9(&mut b, &python).await,
        }
    }
    b.zero().await;
    let passed = b.rows.iter().filter(|r| r["pass"] == true).count();
    println!("{passed} of {} rows passed", b.rows.len());
    if !not_run.is_empty() {
        println!(
            "stopped at the first fault; not run: {}",
            not_run.join(", ")
        );
    }
    if let Some(dir) = &b.out {
        let body = json!({"rate_hz": fs, "rehearse": rehearse, "network": network,
                          "stop_bound": stop_bound, "rows": b.rows, "not_run": not_run});
        let _ = std::fs::create_dir_all(dir).and_then(|()| {
            std::fs::write(
                dir.join("rows.json"),
                serde_json::to_vec_pretty(&body).unwrap_or_default(),
            )
        });
        println!("rows written to {}", dir.display());
    }
    if let (Some(root), None) = (data_root, &out) {
        let _ = std::fs::remove_dir_all(root);
    }
    // Every drive at zero at the end: no run is left live.
    let s = b.c.state().await;
    if ["armed", "running", "held", "review", "stopping"]
        .contains(&s["state"].as_str().unwrap_or(""))
        || b.c.lost.is_some()
    {
        eprintln!(
            "a run may still be live (state {}, connection {}): the service's orphan clock \
             safe-stops it at its timeout",
            s["state"],
            b.c.lost.as_deref().unwrap_or("open")
        );
        std::process::exit(1);
    }
    if passed < b.rows.len() {
        std::process::exit(1);
    }
}
