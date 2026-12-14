//! The Open Benchmark Set's `structure.json` as the simulator runs it: what the run takes
//! from the file, the structure in the player's keys (case schema `mm-x4-case/2`) with
//! only the outputs a run reads, and the linear tier's modal plant. The same reading as
//! the MIMO Sine runner's (`msnb_run/main.rs`, `load_structure`, `runner_structure` and
//! `modal_plant_of`), copied unchanged but for the strict-JSON helpers it needs, so both
//! runners build a structure from the same keys by the same rules.
use hertzforge_hal_sim::{Discretization, ModalPlant, Mode, ModeResponse};
use serde_json::{json, Map, Value};

type Obj = Map<String, Value>;

fn obj<'a>(v: &'a Value, what: &str) -> Result<&'a Obj, String> {
    v.as_object()
        .ok_or_else(|| format!("{what} must be an object"))
}
fn present<'a>(o: &'a Obj, k: &str) -> Option<&'a Value> {
    match o.get(k) {
        None | Some(Value::Null) => None,
        Some(v) => Some(v),
    }
}
fn f64_list(v: &Value, what: &str) -> Result<Vec<f64>, String> {
    v.as_array()
        .ok_or_else(|| format!("{what} must be a list"))?
        .iter()
        .map(|x| {
            x.as_f64()
                .filter(|x| x.is_finite())
                .ok_or_else(|| format!("{what} holds a value that is not a finite number"))
        })
        .collect()
}

/// What the run takes from `structure.json`.
pub struct Structure {
    /// `jointed` (the level-rule tiers) or `modal` (the linear tier).
    pub kind: String,
    pub raw: Value,
    /// Output names, all of them, and their roles.
    pub names: Vec<String>,
    pub roles: Vec<String>,
    pub drive_names: Vec<String>,
    pub n_modes: usize,
}

pub fn load_structure(bytes: &[u8]) -> Result<Structure, String> {
    let raw: Value = serde_json::from_slice(bytes).map_err(|e| format!("structure.json: {e}"))?;
    let o = obj(&raw, "structure.json")?;
    let kind = match o.get("kind").and_then(Value::as_str) {
        Some(k @ ("jointed" | "modal")) => k.to_owned(),
        _ => return Err("structure.json: the kind is not jointed or modal".into()),
    };
    let outs = o
        .get("outputs")
        .and_then(Value::as_array)
        .ok_or("structure.json: no outputs")?;
    let names = outs
        .iter()
        .map(|x| x.get("name").and_then(Value::as_str).map(str::to_owned))
        .collect::<Option<Vec<_>>>()
        .ok_or("structure.json: an output has no name")?;
    let roles = outs
        .iter()
        .map(|x| {
            x.get("role")
                .and_then(Value::as_str)
                .unwrap_or("")
                .to_owned()
        })
        .collect();
    let drive_names = o
        .get("drives")
        .and_then(Value::as_array)
        .ok_or("structure.json: no drives")?
        .iter()
        .map(|x| x.get("name").and_then(Value::as_str).map(str::to_owned))
        .collect::<Option<Vec<_>>>()
        .ok_or("structure.json: a drive has no name")?;
    let n_modes = o
        .get("modes")
        .and_then(Value::as_array)
        .ok_or("structure.json: no modes")?
        .len();
    Ok(Structure {
        kind,
        raw,
        names,
        roles,
        drive_names,
        n_modes,
    })
}

/// The structure as the simulator runs it, in the player's keys (case schema
/// `mm-x4-case/2`), with only the outputs `rows` (in that order): the benchmark set's
/// `to_runner_structure`, with the structure's own step (`simulator.step`) carried.
pub fn runner_structure(st: &Structure, rows: &[usize]) -> Result<Value, String> {
    let o = st.raw.as_object().expect("checked at load");
    let sim = o
        .get("simulator")
        .and_then(Value::as_object)
        .ok_or("structure.json: no simulator block")?;
    let pick = |v: &Value, what: &str| -> Result<Vec<Value>, String> {
        let a = v
            .as_array()
            .ok_or_else(|| format!("{what} is not a list"))?;
        rows.iter()
            .map(|&i| {
                a.get(i)
                    .cloned()
                    .ok_or_else(|| format!("{what} is too short"))
            })
            .collect()
    };
    let n_d = o
        .get("n_drives")
        .and_then(Value::as_u64)
        .ok_or("structure.json: no n_drives")? as usize;
    if st.kind == "modal" {
        // The linear tier: `to_runner_structure`'s modal object (mm-x4-case/1).
        if present(sim, "softening").is_some() {
            return Err("structure.json: a modal structure with softening is not run here".into());
        }
        let mut modes = Vec::new();
        for (k, m) in o["modes"]
            .as_array()
            .expect("checked at load")
            .iter()
            .enumerate()
        {
            let zeta = m
                .get("zeta")
                .and_then(Value::as_f64)
                .filter(|z| *z > 0.0)
                .ok_or_else(|| format!("mode {k} has no damping ratio above 0"))?;
            modes.push(json!({
                "f_hz": m.get("f_hz").cloned().ok_or_else(|| format!("mode {k} has no f_hz"))?,
                "q": 1.0 / (2.0 * zeta),
                "drive_shape": m.get("drive_shape").cloned().ok_or_else(|| format!("mode {k} has no drive_shape"))?,
                "output_shape": Value::Array(pick(
                    m.get("output_shape").ok_or_else(|| format!("mode {k} has no output_shape"))?,
                    &format!("mode {k} output_shape"),
                )?),
                "response": "acceleration",
            }));
        }
        let residual = match sim.get("residual").and_then(Value::as_array) {
            Some(r) if !r.is_empty() => {
                let mut out = Vec::new();
                for &i in rows {
                    for j in 0..n_d {
                        out.push(
                            r.get(i * n_d + j)
                                .cloned()
                                .ok_or("simulator.residual is too short")?,
                        );
                    }
                }
                out
            }
            _ => Vec::new(),
        };
        return Ok(json!({
            "kind": "modal", "n_outputs": rows.len(), "n_drives": n_d,
            "feedthrough": sim.get("feedthrough").cloned().unwrap_or(json!(0.0)),
            "residual": residual,
            "transport_delay_samples": sim.get("transport_delay_samples").cloned().unwrap_or(json!(0)),
            "modes": modes,
            "discretization": sim.get("discretization").cloned().unwrap_or(Value::Null),
        }));
    }
    let mut modes = Vec::new();
    for (k, m) in o["modes"]
        .as_array()
        .expect("checked at load")
        .iter()
        .enumerate()
    {
        let m = obj(m, &format!("mode {k}"))?;
        let mut mode = Map::new();
        for key in ["f_hz", "zeta", "drive_shape", "reference_amplitude"] {
            mode.insert(
                key.into(),
                m.get(key)
                    .cloned()
                    .ok_or_else(|| format!("mode {k} has no {key}"))?,
            );
        }
        mode.insert(
            "output_shape".into(),
            Value::Array(pick(
                m.get("output_shape")
                    .ok_or_else(|| format!("mode {k} has no output_shape"))?,
                &format!("mode {k} output_shape"),
            )?),
        );
        if let Some(l) = present(m, "level") {
            mode.insert("level".into(), l.clone());
        }
        modes.push(Value::Object(mode));
    }
    let law = o.get("level_law").and_then(Value::as_object);
    let mut joint = Map::new();
    if let Some(l) = law {
        for k in [
            "delta",
            "damping_gain",
            "freq_exponent",
            "damping_exponent",
            "decay_cycles",
        ] {
            if let Some(v) = l.get(k) {
                joint.insert(k.into(), v.clone());
            }
        }
    }
    // The residual is `n_outputs x n_drives` row-major, or empty.
    let residual = match sim.get("residual").and_then(Value::as_array) {
        Some(r) if !r.is_empty() => {
            let mut out = Vec::new();
            for &i in rows {
                for j in 0..n_d {
                    out.push(
                        r.get(i * n_d + j)
                            .cloned()
                            .ok_or("simulator.residual is too short")?,
                    );
                }
            }
            out
        }
        _ => Vec::new(),
    };
    let output_delays = match sim.get("output_delays_s").and_then(Value::as_array) {
        Some(d) if !d.is_empty() => pick(&Value::Array(d.clone()), "simulator.output_delays_s")?,
        _ => Vec::new(),
    };
    let mut s = json!({
        "kind": "jointed",
        "n_outputs": rows.len(),
        "n_drives": n_d,
        "feedthrough": sim.get("feedthrough").cloned().unwrap_or(json!(0.0)),
        "residual": residual,
        "transport_delay_samples": sim.get("transport_delay_samples").cloned().unwrap_or(json!(0)),
        "modes": modes,
        "joint": if joint.is_empty() { Value::Null } else { Value::Object(joint) },
        "output_delays_s": output_delays,
    });
    if let Some(step) = present(sim, "step") {
        s["step"] = step.clone();
    }
    Ok(s)
}

/// The linear tier's structure as the simulator runs it: the research runner's own reading
/// of a modal object (`x4_runner`'s structure builder), for the keys `runner_structure` writes.
/// Measurement noise, when the case asks for it, is on every channel the run reads.
pub fn modal_plant_of(rs: &Value) -> Result<ModalPlant, String> {
    let n_o = rs["n_outputs"].as_u64().ok_or("n_outputs")? as usize;
    let n_d = rs["n_drives"].as_u64().ok_or("n_drives")? as usize;
    let vec_of = |v: &Value, what: &str| -> Result<Vec<f64>, String> { f64_list(v, what) };
    let mut modes = Vec::new();
    for (k, m) in rs["modes"].as_array().ok_or("modes")?.iter().enumerate() {
        let ds = vec_of(&m["drive_shape"], &format!("mode {k} drive_shape"))?;
        let os = vec_of(&m["output_shape"], &format!("mode {k} output_shape"))?;
        if ds.len() != n_d || os.len() != n_o {
            return Err(format!(
                "mode {k}: the shapes are not {n_d} drives and {n_o} outputs"
            ));
        }
        let mut md = Mode::new(
            m["f_hz"].as_f64().ok_or_else(|| format!("mode {k} f_hz"))?,
            m["q"].as_f64().ok_or_else(|| format!("mode {k} q"))?,
            ds,
            os,
        );
        md.response = ModeResponse::Acceleration;
        modes.push(md);
    }
    let mut mp = ModalPlant::new(n_o, n_d, modes);
    mp.feedthrough = rs["feedthrough"].as_f64().unwrap_or(0.0);
    mp.residual = vec_of(&rs["residual"], "residual")?;
    mp.transport_delay_samples = rs["transport_delay_samples"].as_u64().unwrap_or(0) as usize;
    mp.discretization = match rs.get("discretization").filter(|d| !d.is_null()) {
        None => Discretization::Biquad,
        Some(d) => match d.get("kind").and_then(Value::as_str) {
            Some("biquad") => Discretization::Biquad,
            Some("fitted") => Discretization::Fitted {
                taps: d.get("taps").and_then(Value::as_u64).unwrap_or(9) as usize,
                delay: d.get("delay").and_then(Value::as_u64).unwrap_or(4) as usize,
                band_hz: d
                    .get("band_hz")
                    .and_then(Value::as_f64)
                    .ok_or("a fitted discretization needs band_hz")?,
            },
            _ => return Err("the discretization is not biquad or fitted".into()),
        },
    };
    Ok(mp)
}
