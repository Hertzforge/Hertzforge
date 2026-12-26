//! What a run's record says of its pass conditions (docs/run-folder.md). Every number is
//! read from the run's own files; nothing is asked of the module that ran it.

use super::{no_judgment, Alarms, Facts, Limit, Share, Stretches, Terms};
use hertzforge_dsp::spectrum_offline::{psd_welch_with, Detrend};
use serde_json::Value;
use std::io::{Read, Seek, SeekFrom};
use std::path::Path;

/// The most samples of one channel read at a time.
const CHUNK: usize = 1 << 16;

fn json_of(path: &Path) -> Result<Value, String> {
    let text = std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    serde_json::from_slice(&text).map_err(|e| format!("{}: {e}", path.display()))
}

/// The lines of a `.jsonl` file; a last one cut short is left out. Any other that cannot be
/// read is an error: what it said, and whether more was lost with it, is not known.
fn lines_of(path: &Path) -> Result<Vec<Value>, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("{}: {e}", path.display()))?;
    let mut out = Vec::new();
    for (i, line) in text.split_inclusive('\n').enumerate() {
        match serde_json::from_str(line) {
            Ok(v) => out.push(v),
            Err(_) if !line.ends_with('\n') => {}
            Err(_) => return Err(format!("{}: line {} cannot be read", path.display(), i + 1)),
        }
    }
    Ok(out)
}

/// The run's module, or why the folder is no finished run.
fn module_of(folder: &Path) -> Result<(Value, Value, String), String> {
    let run = json_of(&folder.join("run.json"))?;
    let end = json_of(&folder.join("end.json"))
        .map_err(|_| "the run's record has no end, so the run is not finished".to_owned())?;
    let module = run["test"]
        .as_str()
        .ok_or("run.json names no module")?
        .to_owned();
    Ok((run, end, module))
}

/// What the record in `folder` says, as far as `terms` ask.
pub fn read(folder: &Path, terms: &Terms) -> Result<Facts, String> {
    let (run, end, module) = module_of(folder)?;
    let outcome = &end["outcome"];
    let mut f = Facts {
        run_uid: run["run_uid"].as_str().unwrap_or_default().to_owned(),
        reason: outcome["reason"].as_str().unwrap_or("unknown").to_owned(),
        message: outcome["message"].as_str().unwrap_or_default().to_owned(),
        full_level_s: outcome["full_level_s"].as_f64(),
        scheduled_s: None,
        controls: Vec::new(),
        judged_on: outcome["judged_on"].as_str().unwrap_or_default().to_owned(),
        stretches: Err("the test does not ask for it".into()),
        stretch: String::new(),
        limits: Vec::new(),
        alarms: Err("the module's log is not read".into()),
        module,
    };
    if no_judgment(&f.module).is_some() {
        return Ok(f);
    }
    let setup = json_of(&folder.join("setup.json"))?;
    f.scheduled_s = setup["resolved"]["schedule"]["full_level_s"].as_f64();
    for j in outcome["judged"].as_array().into_iter().flatten() {
        if j["role"] == "control" {
            let channel = j["index"].as_u64().map(|c| c as u32);
            f.controls.push(Share {
                label: j["label"].as_str().map_or_else(
                    || format!("channel {}", channel.unwrap_or(0)),
                    str::to_owned,
                ),
                channel,
                judged: j["judged"].as_u64().unwrap_or(0),
                within: j["within"].as_u64().unwrap_or(0),
            });
        }
    }
    // A control the outcome leaves out is one nothing was judged of. Under virtual control the
    // outcome judges degrees of freedom, not the gauges of the setup.
    let resolved = &setup["resolved"];
    if f.module == "mimo_random" && resolved["space"]["kind"] != "virtual" {
        for c in resolved["channels"]["controls"]
            .as_array()
            .into_iter()
            .flatten()
        {
            let channel = c["channel"].as_u64().map(|c| c as u32);
            if f.controls.iter().all(|s| s.channel != channel) {
                f.controls.push(Share {
                    label: c["label"].as_str().map_or_else(
                        || format!("channel {}", channel.unwrap_or(0)),
                        str::to_owned,
                    ),
                    channel,
                    judged: 0,
                    within: 0,
                });
            }
        }
    }
    let log = lines_of(&folder.join("log.jsonl"));
    let at_level = log
        .as_ref()
        .map_err(Clone::clone)
        .and_then(|l| full_level(l));
    // A log with no word of a time at full level that the outcome states has lost its lines, and
    // the alarms among them.
    let whole = match (&at_level, f.full_level_s) {
        (Err(why), Some(s)) if s > 0.0 => Err(why.clone()),
        _ => log,
    };
    f.alarms = whole.map(|l| alarms(&l, f.module == "random"));
    if f.module == "mimo_random" {
        if terms.time_percent.is_some() {
            (f.stretches, f.stretch) = (mimo_stretches(folder), "one control loop".into());
        }
        f.limits = mimo_limits(folder, &setup, &at_level);
    } else {
        if terms.time_percent.is_some() {
            match random_stretches(folder, &setup, &at_level) {
                Ok((s, words)) => (f.stretches, f.stretch) = (Ok(s), words),
                Err(why) => f.stretches = Err(why),
            }
        }
        f.limits = random_limits(folder, &setup, outcome);
    }
    Ok(f)
}

/// Whether a state entry goes into full level, or out of it.
fn turns(e: &Value) -> Option<bool> {
    if e["kind"] != "state" {
        return None;
    }
    if e["data"]["to"] == "full_level" {
        Some(true)
    } else {
        (e["data"]["from"] == "full_level").then_some(false)
    }
}

/// The station frames at full level, `[from, to)`.
fn full_level(log: &[Value]) -> Result<Vec<(u64, u64)>, String> {
    let (mut out, mut from) = (Vec::new(), None);
    for e in log {
        match (turns(e), from) {
            (Some(true), None) => {
                from = Some(
                    e["frame"]
                        .as_u64()
                        .ok_or("the log gives full level no frame")?,
                );
            }
            (Some(false), Some(a)) => {
                let b = e["frame"]
                    .as_u64()
                    .ok_or("the log gives full level no frame")?;
                out.push((a, b));
                from = None;
            }
            _ => {}
        }
    }
    if from.is_some() {
        return Err("the log does not say when full level ended".into());
    }
    if out.is_empty() {
        return Err("the log has no time at full level".into());
    }
    Ok(out)
}

/// The alarms of a log. A log that writes an alarm's end (`event`) has an entry where one
/// begins and one where it ends, and an alarm that stood when full level was reached is one
/// at full level. A MIMO log has an entry for each loop in alarm instead.
fn alarms(log: &[Value], ends: bool) -> Alarms {
    let mut a = Alarms::default();
    let (mut at, mut reached) = (false, false);
    // An alarm that stands, and whether its log writes the end.
    let mut stands = None;
    // The frame full level was reached at with an alarm standing.
    let mut stood = None;
    for e in log {
        if let Some(on) = turns(e) {
            if on && !at {
                match stands {
                    Some(true) => {
                        a.at_level += 1;
                        stood = Some(&e["frame"]);
                    }
                    Some(false) => a.unknown = true,
                    None => {}
                }
            }
            at = on;
            reached |= on;
        }
        if e["kind"] != "alarm" {
            continue;
        }
        if e["data"]["event"] == "alarm_cleared" {
            // Judged clear by the loop that reached full level.
            if stands.take().is_some() && at && stood == Some(&e["frame"]) {
                a.at_level -= 1;
            }
            stood = None;
            continue;
        }
        stands = ends.then(|| e["data"]["event"] == "alarm");
        if at {
            a.at_level += 1;
        } else if !reached {
            a.before += 1;
        }
    }
    a
}

// ---- results -----------------------------------------------------------------------------

/// A result's files, and record `at` of them.
struct Stored {
    head: Value,
    bin: Vec<u8>,
    /// The bytes of one record.
    size: usize,
}

impl Stored {
    fn open(folder: &Path, name: &str) -> Result<Stored, String> {
        let at = folder.join("results");
        let head = json_of(&at.join(format!("{name}.json")))?;
        let bin = std::fs::read(at.join(format!("{name}.bin")))
            .map_err(|e| format!("{name}.bin: {e}"))?;
        let size = head["arrays"]
            .as_array()
            .into_iter()
            .flatten()
            .map(|a| {
                let each = if a["dtype"] == "c16" { 16 } else { 8 };
                a["offset"].as_u64().unwrap_or(0) as usize + each * count(a)
            })
            .max()
            .unwrap_or(0);
        Ok(Stored { head, bin, size })
    }

    /// The array `name` of record `at`.
    fn array(&self, at: usize, name: &str) -> Result<Vec<f64>, String> {
        let bad = || format!("the record's \"{name}\" cannot be read");
        let a = self.head["arrays"]
            .as_array()
            .into_iter()
            .flatten()
            .find(|a| a["name"] == name && a["dtype"] == "f8")
            .ok_or_else(bad)?;
        let from = at * self.size + a["offset"].as_u64().ok_or_else(bad)? as usize;
        let bytes = self.bin.get(from..from + 8 * count(a)).ok_or_else(bad)?;
        Ok(bytes
            .as_chunks::<8>()
            .0
            .iter()
            .map(|b| f64::from_le_bytes(*b))
            .collect())
    }
}

fn count(array: &Value) -> usize {
    array["shape"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|n| n.as_u64().unwrap_or(0) as usize)
        .product()
}

/// The percent of lines of `m` inside `low` to `high`, of those with a line to judge by. A
/// line that has one and no reading leaves the whole not judged.
fn percent_inside(m: &[f64], low: &[f64], high: &[f64]) -> Result<f64, String> {
    let (mut judged, mut within) = (0usize, 0usize);
    for ((m, lo), hi) in m.iter().zip(low).zip(high) {
        if !(lo.is_finite() || hi.is_finite()) {
            continue;
        }
        if !m.is_finite() {
            return Err("a line of a control has no reading".into());
        }
        judged += 1;
        within += usize::from(!(*m < *lo || *m > *hi));
    }
    if judged == 0 {
        return Err("a control has no line with an alarm line".into());
    }
    Ok(100.0 * within as f64 / judged as f64)
}

/// How far `m` goes over `ceiling`, dB, on the worst line.
fn over_db(m: &[f64], ceiling: impl Iterator<Item = f64>) -> Result<f64, String> {
    let mut worst: Option<f64> = None;
    for (m, c) in m.iter().zip(ceiling) {
        if !(c.is_finite() && c > 0.0) {
            continue;
        }
        if !m.is_finite() {
            return Err("a line of it has a limit and no reading".into());
        }
        let over = 10.0 * (m.max(f64::MIN_POSITIVE) / c).log10();
        worst = Some(worst.map_or(over, |w| w.max(over)));
    }
    worst.ok_or_else(|| "no line of it has a limit and a reading".into())
}

// ---- MIMO Random -------------------------------------------------------------------------

/// Every loop at full level, each control against its own alarm lines.
fn mimo_stretches(folder: &Path) -> Stretches {
    let results = folder.join("results");
    let full: Vec<u64> = lines_of(&results.join("drive_spectra.jsonl"))?
        .iter()
        .filter(|l| l["at_full_level"] == true)
        .filter_map(|l| l["loop_index"].as_u64())
        .collect();
    let reference = Stored::open(folder, "reference")?;
    let (low, high) = (
        reference.array(0, "alarm_lower")?,
        reference.array(0, "alarm_upper")?,
    );
    let spectra = Stored::open(folder, "control_spectra")?;
    let lines = spectra.head["arrays"][0]["shape"][1].as_u64().unwrap_or(0) as usize;
    if lines == 0 {
        return Err("the record's control spectra have no lines".into());
    }
    let kept = lines_of(&results.join("control_spectra.jsonl"))?;
    let mut out = Vec::new();
    for index in full {
        let at = kept
            .iter()
            .position(|l| l["loop_index"] == index)
            .ok_or_else(|| format!("the record has no control spectra of loop {index}"))?;
        let values = spectra.array(at, "values")?;
        if values.len() != low.len() {
            return Err("the control spectra are not on the reference's lines".into());
        }
        let least = values
            .chunks(lines)
            .zip(low.chunks(lines))
            .zip(high.chunks(lines))
            .map(|((m, lo), hi)| percent_inside(m, lo, hi))
            .try_fold(100.0, |least: f64, p| p.map(|p| least.min(p)))?;
        out.push(least);
    }
    Ok(out)
}

/// The name of a run's control `n` (from 0), and the line farthest outside its abort lines in
/// the last control spectra kept: its frequency and the dB from the reference.
pub fn outside_abort(folder: &Path, n: usize) -> (Option<String>, Option<(f64, f64)>) {
    let Ok(reference) = Stored::open(folder, "reference") else {
        return (None, None);
    };
    let label = reference.head["channels"]["labels"][n].as_str();
    let name = label.map(|l| l.trim_start_matches("control ").to_owned());
    let worst = || -> Option<(f64, f64)> {
        let spectra = Stored::open(folder, "control_spectra").ok()?;
        let lines = spectra.head["arrays"][0]["shape"][1].as_u64()? as usize;
        let last = lines_of(&folder.join("results/control_spectra.jsonl")).ok()?;
        let last = last.len().checked_sub(1)?;
        let values = spectra.array(last, "values").ok()?;
        let error = spectra.array(last, "error_db").ok()?;
        let (low, high) = (
            reference.array(0, "abort_lower").ok()?,
            reference.array(0, "abort_upper").ok()?,
        );
        let x = &spectra.head["abscissa"];
        let (start, step) = (x["start"].as_f64()?, x["step"].as_f64()?);
        (0..lines)
            .filter_map(|k| {
                let i = n * lines + k;
                let v = *values.get(i)?;
                let out = v > *high.get(i)? || v < *low.get(i)?;
                out.then_some((start + step * k as f64, *error.get(i)?))
            })
            .max_by(|a, b| a.1.abs().total_cmp(&b.1.abs()))
    };
    (name, worst())
}

/// Each limit gauge's spectral density over the time at full level, from the inputs as
/// they were recorded: the module keeps no spectrum of them.
fn mimo_limits(
    folder: &Path,
    setup: &Value,
    at_level: &Result<Vec<(u64, u64)>, String>,
) -> Vec<Limit> {
    let rows = setup["resolved"]["channels"]["limits"].as_array();
    rows.into_iter()
        .flatten()
        .map(|l| {
            let channel = l["channel"].as_u64().unwrap_or(0) as u32;
            let label = l["label"]
                .as_str()
                .map_or_else(|| format!("channel {channel}"), str::to_owned);
            let read = || {
                let e = &setup["resolved"]["estimation"];
                let n = e["n_pts"]
                    .as_u64()
                    .filter(|n| *n >= 2)
                    .ok_or("the setup has no frame")?;
                let ceiling = l["ceiling"].as_f64().ok_or("the setup states no ceiling")?;
                let band = &setup["derived"]["band"]["lines"];
                let (Some(a), Some(b)) = (band[0].as_u64(), band[1].as_u64()) else {
                    return Err("the setup states no band".to_owned());
                };
                let window = window_of(&e["window"], n as usize)?;
                let stream = Inputs::open(folder)?;
                let place = stream.place(channel)?;
                let mut sum = Vec::new();
                let mut segments = 0usize;
                for (from, to) in at_level.clone()? {
                    // Pieces share half a frame, so no segment is left out between them.
                    let piece = (CHUNK / n as usize + 1).max(2) as u64 * n;
                    let mut at = from;
                    while at + n <= to {
                        let end = (at + piece).min(to);
                        let x = stream.read(place, at, end)?;
                        let w = psd_welch_with(&x, stream.fs_hz, &window, 0.5, Detrend::None)?;
                        sum.resize(w.values.len().max(sum.len()), 0.0);
                        for (s, v) in sum.iter_mut().zip(&w.values) {
                            *s += v * w.segments as f64;
                        }
                        segments += w.segments;
                        if end == to {
                            break;
                        }
                        at = end - n / 2;
                    }
                }
                if segments == 0 {
                    return Err("the time at full level is shorter than one frame".into());
                }
                let band: Vec<f64> = sum
                    .get(a as usize..b as usize)
                    .ok_or("the band is not on the frame's lines")?
                    .iter()
                    .map(|v| v / segments as f64)
                    .collect();
                over_db(&band, std::iter::repeat(ceiling))
            };
            Limit {
                over_db: read().map_err(|why| lacks(&label, channel, &why)),
                label,
                channel,
            }
        })
        .collect()
}

/// Which input a limit gauge's judgment lacked, and why.
fn lacks(label: &str, channel: u32, why: &str) -> String {
    if label == format!("channel {channel}") {
        format!("it needs the recorded input of channel {channel}: {why}")
    } else {
        format!("it needs the recorded input of {label} (channel {channel}): {why}")
    }
}

fn window_of(name: &Value, n: usize) -> Result<Vec<f64>, String> {
    match name.as_str() {
        Some("hann") => Ok(hertzforge_dsp::window::hann(n)),
        Some("rectangular") => Ok(vec![1.0; n]),
        _ => Err(format!("the window {name} is not known here")),
    }
}

// ---- Random ------------------------------------------------------------------------------

/// The time at full level in stretches as long as the controller's own average, each made
/// into one control spectrum by the run's composite and judged against the alarm lines.
fn random_stretches(
    folder: &Path,
    setup: &Value,
    at_level: &Result<Vec<(u64, u64)>, String>,
) -> Result<(Vec<f64>, String), String> {
    let r = &setup["resolved"];
    let n = r["acquisition"]["n_pts"]
        .as_u64()
        .filter(|n| *n >= 2)
        .ok_or("the setup has no frame")?;
    let dof = r["control"]["control_dof"].as_f64().filter(|d| *d > 0.0);
    // Frames that do not overlap have two degrees of freedom each.
    let frames = (dof.ok_or("the setup states no degrees of freedom")? / 2.0).ceil() as u64;
    let stream = Inputs::open(folder)?;
    let places = r["control_channels"]
        .as_array()
        .into_iter()
        .flatten()
        .map(|c| stream.place(c.as_u64().unwrap_or(0) as u32))
        .collect::<Result<Vec<_>, _>>()?;
    if places.is_empty() {
        return Err("the setup names no control channel".into());
    }
    let weights: Vec<f64> = r["control"]["weights"]
        .as_array()
        .into_iter()
        .flatten()
        .filter_map(Value::as_f64)
        .collect();
    let weights = if weights.is_empty() {
        vec![1.0; places.len()]
    } else {
        weights
    };
    let most = weights.iter().copied().fold(0.0, f64::max);
    if weights.len() != places.len() || most <= 0.0 {
        return Err("the setup's weights do not fit its control channels".into());
    }
    let composite = r["control"]["composite"].as_str().unwrap_or("?").to_owned();
    let reference = Stored::open(folder, "reference")?;
    let (low, high) = (
        reference.array(0, "alarm_low")?,
        reference.array(0, "alarm_high")?,
    );
    let bins: Vec<usize> = reference
        .array(0, "frequency")?
        .iter()
        .map(|f| (f * n as f64 / stream.fs_hz).round() as usize)
        .collect();
    let window = hertzforge_dsp::window::hann(n as usize);
    let long = frames * n;
    let mut out = Vec::new();
    for (from, to) in at_level.clone()? {
        let mut at = from;
        while at + long <= to {
            let mut whole = vec![f64::NAN; bins.len()];
            for (k, (place, w)) in places.iter().zip(&weights).enumerate() {
                let x = stream.read(*place, at, at + long)?;
                let psd = psd_welch_with(&x, stream.fs_hz, &window, 0.0, Detrend::None)?.values;
                for (all, bin) in whole.iter_mut().zip(&bins) {
                    let v = *psd
                        .get(*bin)
                        .ok_or("the reference is not on the frame's lines")?;
                    *all = match composite.as_str() {
                        "weighted_avg" => {
                            let v = v * w / weights.iter().sum::<f64>();
                            if k == 0 {
                                v
                            } else {
                                *all + v
                            }
                        }
                        "min" => (v * w / most).min(*all),
                        "max" => (v * w / most).max(*all),
                        other => return Err(format!("the composite {other} is not known here")),
                    };
                }
            }
            out.push(percent_inside(&whole, &low, &high)?);
            // The last stretch ends with full level, so no time is left out.
            at = if at + long < to && at + 2 * long > to {
                to - long
            } else {
                at + long
            };
        }
    }
    let seconds = long as f64 / stream.fs_hz;
    if out.is_empty() {
        return Err(format!(
            "full level is shorter than one average of the controller ({seconds:.1} s)"
        ));
    }
    Ok((
        out,
        format!("one average of the controller, {seconds:.1} s"),
    ))
}

/// Each limit gauge's spectrum at the record its outcome was judged on.
fn random_limits(folder: &Path, setup: &Value, outcome: &Value) -> Vec<Limit> {
    let rows = setup["resolved"]["limits"].as_array();
    rows.into_iter()
        .flatten()
        .filter_map(|l| l["channel"].as_u64())
        .map(|channel| {
            let read = || {
                let at = outcome["spectra"]["record"]
                    .as_u64()
                    .filter(|_| outcome["spectra"]["why"] == "full_level")
                    .ok_or("the record kept no spectra at full level")?;
                let limit = Stored::open(folder, &format!("limit_ch{channel}"))?;
                let ceiling = limit.array(0, "ceiling")?;
                let spectra = Stored::open(folder, "response_psd")?;
                let place = spectra.head["channels"]["responses"]
                    .as_array()
                    .into_iter()
                    .flatten()
                    .position(|c| *c == channel)
                    .ok_or("the record kept no spectrum of it")?;
                let values = spectra.array(at as usize, "values")?;
                let n = ceiling.len();
                let own = values.get(place * n..(place + 1) * n);
                over_db(
                    own.ok_or("its spectrum is not on its limit's lines")?,
                    ceiling.into_iter(),
                )
            };
            Limit {
                label: format!("channel {channel}"),
                channel: channel as u32,
                over_db: read(),
            }
        })
        .collect()
}

// ---- the recorded inputs -----------------------------------------------------------------

/// The run's `inputs` stream: 32-bit samples in engineering units, frame by frame.
struct Inputs {
    path: std::path::PathBuf,
    channels: Vec<u64>,
    fs_hz: f64,
    first: u64,
    frames: u64,
}

impl Inputs {
    fn open(folder: &Path) -> Result<Inputs, String> {
        let at = folder.join("streams/inputs");
        let d = json_of(&at.join("stream.json"))
            .map_err(|_| "the run did not record its inputs".to_owned())?;
        if d["gaps"].as_array().is_some_and(|g| !g.is_empty()) {
            return Err("the recorded inputs have a gap".into());
        }
        if d["complete"] != true || !d["fault"].is_null() {
            return Err("the recorded inputs are not whole".into());
        }
        Ok(Inputs {
            path: at.join("telemetry.f32"),
            channels: d["channels"]
                .as_array()
                .into_iter()
                .flatten()
                .map(|c| c["index"].as_u64().unwrap_or(0))
                .collect(),
            fs_hz: d["fs_hz"]
                .as_f64()
                .filter(|f| *f > 0.0)
                .ok_or("the inputs have no rate")?,
            first: d["first_station_frame"].as_u64().unwrap_or(0),
            frames: d["frames"].as_u64().unwrap_or(0),
        })
    }

    fn place(&self, channel: u32) -> Result<usize, String> {
        self.channels
            .iter()
            .position(|c| *c == u64::from(channel))
            .ok_or_else(|| format!("the recorded inputs do not have channel {channel}"))
    }

    /// Station frames `[from, to)` of one channel.
    fn read(&self, place: usize, from: u64, to: u64) -> Result<Vec<f64>, String> {
        let short = || "the recorded inputs do not cover the time at full level".to_owned();
        let at = from.checked_sub(self.first).ok_or_else(short)?;
        let n = to.saturating_sub(from);
        if at + n > self.frames {
            return Err(short());
        }
        let width = self.channels.len() as u64 * 4;
        let mut f = std::fs::File::open(&self.path).map_err(|e| e.to_string())?;
        f.seek(SeekFrom::Start(at * width))
            .map_err(|e| e.to_string())?;
        let mut bytes = vec![0u8; (n * width) as usize];
        f.read_exact(&mut bytes).map_err(|_| short())?;
        Ok(bytes
            .chunks_exact(width as usize)
            .map(|frame| {
                let b = &frame[4 * place..4 * place + 4];
                f64::from(f32::from_le_bytes(b.try_into().unwrap_or_default()))
            })
            .collect())
    }
}
