//! A plant given to the simulator as a file (`docs/plant-file.md`).
//!
//! The simulator's own plants are standard ones, chosen by name or by a table's size.
//! A study of a real test article needs that article: its modes or its measured FRFs
//! at the test's own drives and gauges. `station.select` on the simulator names one
//! such plant by its file and the file's SHA-256, and the station holds it. A test
//! type that plays a given plant then plays it on its channel table's rows.
//!
//! The file is one JSON object. It names the plant's rows, and holds either modes or
//! an FRF matrix:
//!
//! ```text
//! {"kind": "modal", "name": "...",
//!  "outputs": [{"dof": "101X+", "quantity": "acceleration", "unit": "g"}, ...],
//!  "drives": [{"dof": "5Z+", "unit": "V"}, ...],
//!  "modes": [{"f_hz", "q", "drive_shape": [drives], "output_shape": [outputs],
//!             "response": "acceleration" | "bandpass"}, ...],
//!  "feedthrough": 0.0, "residual": [], "transport_delay_samples": 0,
//!  "discretization": {"kind": "fitted", "band_hz": 4400.0, "taps": 9, "delay": 4},
//!  "softening": {"modes": [...], "reference_rms": [...], "fraction": 0.16,
//!                "smoothing": 0.25, "read_samples": 8192, "log": "softening.csv"},
//!  "noise_rms": 0.286, "noise_seed": 1}
//!
//! {"kind": "frf", "name": "...", "outputs": [...], "drives": [...],
//!  "frf": {"df_hz": 1.0, "re": [lines x outputs x drives], "im": [...],
//!          "block_frames": 256},
//!  "transport_delay_samples": 0, "noise_rms": 0.01, "noise_seed": 1}
//! ```
//!
//! A drive shape and an FRF are per volt of drive. An output is in the unit its row
//! names: the simulator reads a plant's outputs in those units as they are and does
//! not apply a channel table's sensitivities, so a table row in another unit is
//! refused. `noise_rms` is the standard deviation of the white noise added to every
//! output, in the outputs' units. A softening `log` is a path the plant appends each
//! read's mode frequencies to; a relative one is taken beside the plant file.
//!
//! A channel table's rows are matched to the plant's by degree of freedom (the row's
//! node and direction), never by position or count: [`PlantFile::on_table`] gives the
//! plant on a table's rows in the table's order. Plant rows the table does not hold
//! are left out; a drive left out is not driven.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable};
use hertzforge_hal_sim::{
    Discretization, FrfPlant, ModalPlant, ModalSoftening, Mode, ModeResponse, PlantModel,
};
use hertzforge_sdm::{MatrixStack, C64};
use hertzforge_station::SimGivenPlant;
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

/// The noise a plant that names none gets, in its outputs' units: the standard plants'.
const DEFAULT_NOISE_RMS: f64 = 1e-4;
/// The noise seed a plant that names none gets: the standard plants'.
const DEFAULT_NOISE_SEED: u64 = 0x4D49_4D4F;

/// One output or drive of a plant.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PlantRow {
    /// The degree of freedom, as the analysis side spells it (`101X+`).
    pub dof: String,
    /// The quantity (`acceleration`, `force`, ...), or empty when the file names none.
    pub quantity: String,
    /// The unit the row's values are in.
    pub unit: String,
}

impl PlantRow {
    fn to_json(&self) -> Value {
        json!({"dof": self.dof, "quantity": self.quantity, "unit": self.unit})
    }
}

/// A plant read from a file.
#[derive(Debug, Clone, PartialEq)]
pub struct PlantFile {
    /// The plant's own name, or its file's.
    pub name: String,
    /// The file it was read from.
    pub path: PathBuf,
    /// The file's SHA-256, in hex.
    pub sha256: String,
    pub outputs: Vec<PlantRow>,
    pub drives: Vec<PlantRow>,
    /// The plant on its own rows: a modal plant or one that plays an FRF matrix.
    pub model: PlantModel,
    /// Standard deviation of the noise on every output, in the outputs' units.
    pub noise_rms: f64,
    pub noise_seed: u64,
}

impl PlantFile {
    /// Read and check the plant at `path`, whose bytes have the SHA-256 `sha256`.
    pub fn load(path: &Path, sha256: &str) -> Result<PlantFile, String> {
        let bytes = std::fs::read(path)
            .map_err(|e| format!("{} could not be read: {e}", path.display()))?;
        let found: String = Sha256::digest(&bytes)
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        if !found.eq_ignore_ascii_case(sha256.trim()) {
            return Err(format!(
                "{} has the SHA-256 {found}, not {}: it is not the file that was named",
                path.display(),
                sha256.trim()
            ));
        }
        let value: Value = serde_json::from_slice(&bytes)
            .map_err(|e| format!("{} is not JSON: {e}", path.display()))?;
        let folder = path.parent().unwrap_or_else(|| Path::new("."));
        let stem = path
            .file_stem()
            .map(|s| s.to_string_lossy().into_owned())
            .unwrap_or_else(|| "plant".to_owned());
        let mut plant =
            parse(&value, folder, &stem).map_err(|e| format!("{}: {e}", path.display()))?;
        plant.path = path.to_path_buf();
        plant.sha256 = found;
        Ok(plant)
    }

    /// `modal` or `frf`.
    pub fn kind(&self) -> &'static str {
        match self.model {
            PlantModel::Frf(_) => "frf",
            _ => "modal",
        }
    }

    /// The plant as `station.select` and `station.list` state it.
    pub fn to_json(&self) -> Value {
        let mut said = json!({
            "name": self.name,
            "kind": self.kind(),
            "path": self.path.display().to_string(),
            "sha256": self.sha256,
            "outputs": self.outputs.iter().map(PlantRow::to_json).collect::<Vec<_>>(),
            "drives": self.drives.iter().map(PlantRow::to_json).collect::<Vec<_>>(),
        });
        if let PlantModel::Modal(m) = &self.model {
            if let Some(soft) = m.softening.as_ref().filter(|s| !s.modes.is_empty()) {
                said["softening"] = json!({"modes": soft.modes.len(), "fraction": soft.fraction});
            }
        }
        said
    }

    /// The plant on `table`'s rows: its enabled measurement rows (every role but
    /// Drive) are the plant's inputs in the table's order, and its enabled Drive rows
    /// the plant's drives. A row is found by its node and direction, and by its type
    /// when the plant has two outputs there. Every row that cannot be placed is said,
    /// by its number.
    pub fn on_table(&self, table: &ChannelTable) -> Result<SimGivenPlant, Vec<String>> {
        let mut errors = Vec::new();
        let (mut outs, mut drives) = (Vec::new(), Vec::new());
        let mut driven: Vec<(usize, u32)> = Vec::new();
        for ch in table.channels.iter().filter(|c| c.enabled) {
            let drive = ch.role == ChannelRole::Drive;
            let rows = if drive { &self.drives } else { &self.outputs };
            match place(ch, rows, if drive { "drive" } else { "output" }) {
                Ok(i) if drive => match driven.iter().find(|(at, _)| *at == i) {
                    Some((_, other)) => errors.push(format!(
                        "rows {other} and {} are both drives at {}, and the structure has one \
                         drive there",
                        ch.index, rows[i].dof
                    )),
                    None => {
                        driven.push((i, ch.index));
                        drives.push(i);
                    }
                },
                Ok(i) => outs.push(i),
                Err(e) => errors.push(e),
            }
        }
        if !errors.is_empty() {
            return Err(errors);
        }
        Ok(SimGivenPlant {
            name: self.name.clone(),
            sha256: self.sha256.clone(),
            model: rows_of(&self.model, &outs, &drives),
            noise_rms: self.noise_rms,
            noise_seed: self.noise_seed,
        })
    }
}

/// The degree of freedom a table row names, or why it names none.
fn dof_of(ch: &Channel) -> Result<String, String> {
    match (ch.analysis.node, ch.analysis.direction.trim()) {
        (Some(node), direction) if !direction.is_empty() => Ok(format!("{node}{direction}")),
        _ => Err(format!(
            "row {} has no node and direction, and a structure's rows are found by them",
            ch.index
        )),
    }
}

/// The index of the plant row `ch` is, among `rows` (the plant's outputs or drives).
fn place(ch: &Channel, rows: &[PlantRow], what: &str) -> Result<usize, String> {
    let dof = dof_of(ch)?;
    let quantity = ch.analysis.channel_type.trim();
    let at: Vec<usize> = (0..rows.len()).filter(|&i| rows[i].dof == dof).collect();
    if at.is_empty() {
        return Err(format!(
            "row {} is at {dof}, and the structure has no {what} there",
            ch.index
        ));
    }
    let typed: Vec<usize> = at
        .iter()
        .copied()
        .filter(|&i| {
            quantity.is_empty() || rows[i].quantity.is_empty() || rows[i].quantity == quantity
        })
        .collect();
    let i = match typed.as_slice() {
        [i] => *i,
        [] => {
            return Err(format!(
                "row {} at {dof} is {quantity}, and the structure's {what} there is {}",
                ch.index, rows[at[0]].quantity
            ))
        }
        _ => {
            return Err(format!(
                "row {} is at {dof}, where the structure has {} {what}s; set the row's type to \
                 the one it reads",
                ch.index,
                typed.len()
            ))
        }
    };
    let unit = ch.units.name();
    if unit != rows[i].unit {
        return Err(format!(
            "row {} at {dof} is in {unit} and the structure's {what} there is in {}; the \
             simulator reads a structure in its own units",
            ch.index, rows[i].unit
        ));
    }
    Ok(i)
}

/// `model` on the outputs `outs` and the drives `drives` of its own, in that order.
fn rows_of(model: &PlantModel, outs: &[usize], drives: &[usize]) -> PlantModel {
    match model {
        PlantModel::Modal(m) => {
            let modes = m
                .modes
                .iter()
                .map(|mode| Mode {
                    input_shape: drives.iter().map(|&d| mode.input_shape[d]).collect(),
                    output_shape: outs.iter().map(|&o| mode.output_shape[o]).collect(),
                    ..mode.clone()
                })
                .collect();
            let residual = if m.residual.is_empty() {
                Vec::new()
            } else {
                outs.iter()
                    .flat_map(|&o| drives.iter().map(move |&d| m.residual[o * m.n_drives + d]))
                    .collect()
            };
            PlantModel::Modal(ModalPlant {
                n_inputs: outs.len(),
                n_drives: drives.len(),
                modes,
                residual,
                ..m.clone()
            })
        }
        PlantModel::Frf(f) => {
            let lines = f.stack.lines();
            let mut stack = MatrixStack::zeros(lines, outs.len(), drives.len());
            for line in 0..lines {
                for (r, &o) in outs.iter().enumerate() {
                    for (c, &d) in drives.iter().enumerate() {
                        stack.set(line, r, c, f.stack.get(line, o, d));
                    }
                }
            }
            PlantModel::Frf(FrfPlant { stack, ..f.clone() })
        }
        other => other.clone(),
    }
}

/// A small modal plant for the tests of the code that holds and plays one: outputs
/// `1X+` and `2Z+` in g, a drive at `5Z+`, and modes at 120 and 480 Hz.
#[cfg(test)]
pub(crate) fn test_plant() -> PlantFile {
    let value = json!({"kind": "modal", "name": "bracket",
        "outputs": [{"dof": "1X+", "quantity": "acceleration", "unit": "g"},
                    {"dof": "2Z+", "quantity": "acceleration", "unit": "g"}],
        "drives": [{"dof": "5Z+", "unit": "V"}],
        "modes": [{"f_hz": 120.0, "q": 50.0, "drive_shape": [1.0], "output_shape": [0.5, -0.25]},
                  {"f_hz": 480.0, "q": 50.0, "drive_shape": [0.3], "output_shape": [0.1, 0.2]}],
        "transport_delay_samples": 3, "noise_rms": 0.002, "noise_seed": 11});
    let mut plant = parse(&value, Path::new("."), "plant").unwrap();
    plant.sha256 = "ab".repeat(32);
    plant
}

type Obj = Map<String, Value>;

/// `value` as an object with no key outside `keys`.
fn object<'a>(value: &'a Value, what: &str, keys: &[&str]) -> Result<&'a Obj, String> {
    let o = value
        .as_object()
        .ok_or_else(|| format!("{what} is not an object"))?;
    match o.keys().find(|k| !keys.contains(&k.as_str())) {
        Some(k) => Err(format!("{what} has a key that is not read, \"{k}\"")),
        None => Ok(o),
    }
}

fn number(o: &Obj, key: &str, what: &str) -> Result<Option<f64>, String> {
    match o.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v
            .as_f64()
            .filter(|x| x.is_finite())
            .map(Some)
            .ok_or_else(|| format!("{what}: \"{key}\" is not a number")),
    }
}

fn need(o: &Obj, key: &str, what: &str) -> Result<f64, String> {
    number(o, key, what)?.ok_or_else(|| format!("{what} needs \"{key}\""))
}

fn count(o: &Obj, key: &str, what: &str) -> Result<Option<usize>, String> {
    match o.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v
            .as_u64()
            .map(|n| Some(n as usize))
            .ok_or_else(|| format!("{what}: \"{key}\" is not a whole number")),
    }
}

fn numbers(o: &Obj, key: &str, what: &str) -> Result<Vec<f64>, String> {
    let wrong = || format!("{what}: \"{key}\" is not a list of numbers");
    match o.get(key) {
        None | Some(Value::Null) => Ok(Vec::new()),
        Some(v) => v
            .as_array()
            .ok_or_else(wrong)?
            .iter()
            .map(|x| x.as_f64().filter(|x| x.is_finite()).ok_or_else(wrong))
            .collect(),
    }
}

fn text<'a>(o: &'a Obj, key: &str, what: &str) -> Result<Option<&'a str>, String> {
    match o.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(v) => v
            .as_str()
            .map(Some)
            .ok_or_else(|| format!("{what}: \"{key}\" is not text")),
    }
}

/// The plant's `outputs` or `drives`: at least one row, each with a degree of freedom
/// and a unit, no two the same (the same place, and with `by_quantity` the same
/// quantity too).
fn rows(o: &Obj, key: &str, by_quantity: bool) -> Result<Vec<PlantRow>, String> {
    let listed = o
        .get(key)
        .and_then(Value::as_array)
        .filter(|r| !r.is_empty())
        .ok_or_else(|| format!("the structure needs \"{key}\", at least one row"))?;
    let mut out: Vec<PlantRow> = Vec::with_capacity(listed.len());
    for (i, r) in listed.iter().enumerate() {
        let what = format!("{key} row {i}");
        let r = object(r, &what, &["dof", "quantity", "unit"])?;
        let named = |k: &str| -> Result<String, String> {
            match text(r, k, &what)?.map(str::trim) {
                Some(t) if !t.is_empty() => Ok(t.to_owned()),
                _ => Err(format!("{what} needs \"{k}\"")),
            }
        };
        let row = PlantRow {
            dof: named("dof")?,
            quantity: text(r, "quantity", &what)?.unwrap_or("").trim().to_owned(),
            unit: named("unit")?,
        };
        if let Some(j) = out
            .iter()
            .position(|x| x.dof == row.dof && (!by_quantity || x.quantity == row.quantity))
        {
            let both = if by_quantity && !row.quantity.is_empty() {
                format!("both {} at", row.quantity)
            } else {
                "both at".to_owned()
            };
            return Err(format!("{key} rows {j} and {i} are {both} {}", row.dof));
        }
        out.push(row);
    }
    Ok(out)
}

/// The plant a file's JSON describes, with no path or checksum yet.
fn parse(value: &Value, folder: &Path, stem: &str) -> Result<PlantFile, String> {
    let what = "the structure";
    let kind = value
        .get("kind")
        .and_then(Value::as_str)
        .unwrap_or_default();
    let shared = [
        "kind",
        "name",
        "outputs",
        "drives",
        "transport_delay_samples",
        "noise_rms",
        "noise_seed",
    ];
    let own: &[&str] = match kind {
        "modal" => &[
            "modes",
            "feedthrough",
            "residual",
            "discretization",
            "softening",
        ],
        "frf" => &["frf"],
        other => {
            return Err(format!(
                "a structure of kind \"{other}\" is not played; the kinds are \"modal\" and \"frf\""
            ))
        }
    };
    let keys: Vec<&str> = shared.iter().chain(own).copied().collect();
    let o = object(value, what, &keys)?;
    // Two outputs may sit at one degree of freedom when they read different
    // quantities; a drive is its place alone.
    let outputs = rows(o, "outputs", true)?;
    let drives = rows(o, "drives", false)?;
    let delay = count(o, "transport_delay_samples", what)?.unwrap_or(0);
    let model = if kind == "modal" {
        let mut plant = modal(o, outputs.len(), drives.len(), folder)?;
        plant.transport_delay_samples = delay;
        PlantModel::Modal(plant)
    } else {
        let mut plant = frf(o, outputs.len(), drives.len())?;
        plant.transport_delay_samples = delay;
        PlantModel::Frf(plant)
    };
    let noise_rms = number(o, "noise_rms", what)?.unwrap_or(DEFAULT_NOISE_RMS);
    if noise_rms < 0.0 {
        return Err(format!(
            "\"noise_rms\" is {noise_rms}, and it must be zero or more"
        ));
    }
    let noise_seed = match o.get("noise_seed") {
        None | Some(Value::Null) => DEFAULT_NOISE_SEED,
        Some(v) => v
            .as_u64()
            .ok_or("the structure: \"noise_seed\" is not a whole number")?,
    };
    Ok(PlantFile {
        name: text(o, "name", what)?.unwrap_or(stem).to_owned(),
        path: PathBuf::new(),
        sha256: String::new(),
        outputs,
        drives,
        model,
        noise_rms,
        noise_seed,
    })
}

/// A `modal` plant's modes and the rest of its own keys.
fn modal(o: &Obj, n_outputs: usize, n_drives: usize, folder: &Path) -> Result<ModalPlant, String> {
    let what = "the structure";
    let listed = o
        .get("modes")
        .and_then(Value::as_array)
        .filter(|m| !m.is_empty())
        .ok_or("a modal structure needs \"modes\", at least one")?;
    let mut modes = Vec::with_capacity(listed.len());
    for (i, m) in listed.iter().enumerate() {
        let what = format!("mode {i}");
        let m = object(
            m,
            &what,
            &["f_hz", "q", "drive_shape", "output_shape", "response"],
        )?;
        let drive = numbers(m, "drive_shape", &what)?;
        let output = numbers(m, "output_shape", &what)?;
        if drive.len() != n_drives || output.len() != n_outputs {
            return Err(format!(
                "mode {i} has {} drive and {} output shape values, and the structure has \
                 {n_drives} drives and {n_outputs} outputs",
                drive.len(),
                output.len()
            ));
        }
        let mut mode = Mode::new(need(m, "f_hz", &what)?, need(m, "q", &what)?, drive, output);
        mode.response = match text(m, "response", &what)?.unwrap_or("bandpass") {
            "bandpass" => ModeResponse::Bandpass,
            "acceleration" => ModeResponse::Acceleration,
            other => return Err(format!("mode {i}: response \"{other}\" is not known")),
        };
        modes.push(mode);
    }
    let count_of_modes = modes.len();
    let mut plant = ModalPlant::new(n_outputs, n_drives, modes);
    if let Some(feedthrough) = number(o, "feedthrough", what)? {
        plant.feedthrough = feedthrough;
    }
    plant.residual = numbers(o, "residual", what)?;
    if !plant.residual.is_empty() && plant.residual.len() != n_outputs * n_drives {
        return Err(format!(
            "\"residual\" has {} values, and {n_outputs} outputs by {n_drives} drives is {}",
            plant.residual.len(),
            n_outputs * n_drives
        ));
    }
    plant.discretization = match o.get("discretization") {
        None | Some(Value::Null) => Discretization::Biquad,
        Some(d) => {
            let what = "the discretization";
            let d = object(d, what, &["kind", "band_hz", "taps", "delay"])?;
            match text(d, "kind", what)?.unwrap_or("") {
                "biquad" => Discretization::Biquad,
                "fitted" => Discretization::Fitted {
                    taps: count(d, "taps", what)?.unwrap_or(9),
                    delay: count(d, "delay", what)?.unwrap_or(4),
                    band_hz: need(d, "band_hz", "a fitted discretization")?,
                },
                other => return Err(format!("discretization \"{other}\" is not known")),
            }
        }
    };
    plant.softening = match o.get("softening") {
        None | Some(Value::Null) => None,
        Some(s) => {
            let what = "the softening";
            let s = object(
                s,
                what,
                &[
                    "modes",
                    "reference_rms",
                    "fraction",
                    "smoothing",
                    "read_samples",
                    "log",
                ],
            )?;
            let indices = numbers(s, "modes", what)?;
            if indices
                .iter()
                .any(|x| *x < 0.0 || x.fract() != 0.0 || *x >= count_of_modes as f64)
            {
                return Err(format!(
                    "the softening: \"modes\" is a list of mode numbers, 0 to {}",
                    count_of_modes - 1
                ));
            }
            Some(ModalSoftening {
                modes: indices.into_iter().map(|x| x as usize).collect(),
                reference_rms: numbers(s, "reference_rms", what)?,
                fraction: need(s, "fraction", what)?,
                smoothing: number(s, "smoothing", what)?.unwrap_or(0.2),
                read_samples: count(s, "read_samples", what)?.unwrap_or(4096),
                log: text(s, "log", what)?.map(|p| {
                    let p = PathBuf::from(p);
                    if p.is_absolute() {
                        p
                    } else {
                        folder.join(p)
                    }
                }),
            })
        }
    };
    Ok(plant)
}

/// An `frf` plant's matrix: `re` and `im`, line by line, each line row-major outputs
/// by drives.
fn frf(o: &Obj, n_outputs: usize, n_drives: usize) -> Result<FrfPlant, String> {
    let what = "the FRF";
    let f = object(
        o.get("frf").ok_or("an frf structure needs \"frf\"")?,
        what,
        &["df_hz", "re", "im", "block_frames"],
    )?;
    let df_hz = need(f, "df_hz", what)?;
    if df_hz <= 0.0 {
        return Err(format!(
            "the FRF: \"df_hz\" is {df_hz}, and it must be above zero"
        ));
    }
    let (re, im) = (numbers(f, "re", what)?, numbers(f, "im", what)?);
    let per_line = n_outputs * n_drives;
    if re.len() != im.len() || re.len() % per_line != 0 || re.len() < 2 * per_line {
        return Err(format!(
            "the FRF has {} real and {} imaginary values; each is lines by {n_outputs} \
             outputs by {n_drives} drives, with at least two lines",
            re.len(),
            im.len()
        ));
    }
    let data: Vec<C64> = re.iter().zip(&im).map(|(r, i)| C64::new(*r, *i)).collect();
    let stack =
        MatrixStack::from_vec(re.len() / per_line, n_outputs, n_drives, data).map_err(|e| e.0)?;
    let mut plant = FrfPlant::new(stack, df_hz);
    if let Some(block) = count(f, "block_frames", what)? {
        if !block.is_power_of_two() {
            return Err(format!(
                "the FRF: \"block_frames\" is {block}, and it must be a power of two"
            ));
        }
        plant.block_frames = block;
    }
    Ok(plant)
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_channel_table::Units;

    /// A folder of this test's own under the system's temporary one.
    fn folder(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!("sds-sim-plant-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        dir
    }

    fn sha(text: &str) -> String {
        Sha256::digest(text.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect()
    }

    fn load(dir: &Path, text: &str) -> Result<PlantFile, String> {
        let path = dir.join("plant.json");
        std::fs::write(&path, text).unwrap();
        PlantFile::load(&path, &sha(text))
    }

    /// Three outputs (two at node 2: an acceleration and a force) and two drives.
    const MODAL: &str = r#"{"kind": "modal", "name": "bracket",
        "outputs": [{"dof": "1X+", "quantity": "acceleration", "unit": "g"},
                    {"dof": "2Z+", "quantity": "acceleration", "unit": "g"},
                    {"dof": "2Z+", "quantity": "force", "unit": "lbf"}],
        "drives": [{"dof": "5Z+", "unit": "V"}, {"dof": "6Y-", "unit": "V"}],
        "modes": [{"f_hz": 120.0, "q": 50.0, "drive_shape": [1.0, 2.0],
                   "output_shape": [0.5, -0.25, 3.0], "response": "acceleration"},
                  {"f_hz": 480.0, "q": 50.0, "drive_shape": [0.3, 0.4],
                   "output_shape": [0.1, 0.2, 0.7]}],
        "residual": [11, 12, 21, 22, 31, 32],
        "transport_delay_samples": 3,
        "discretization": {"kind": "fitted", "band_hz": 2000.0},
        "softening": {"modes": [0], "reference_rms": [1e-6], "fraction": 0.1, "log": "soft.csv"},
        "noise_rms": 0.002}"#;

    /// Two lines of a 2 by 2 FRF whose element (line, output, drive) is
    /// `100 line + 10 output + drive`, with the imaginary part its negative.
    const FRF: &str = r#"{"kind": "frf", "name": "measured",
        "outputs": [{"dof": "1X+", "quantity": "acceleration", "unit": "g"},
                    {"dof": "2Z+", "quantity": "acceleration", "unit": "g"}],
        "drives": [{"dof": "5Z+", "unit": "V"}, {"dof": "6Y-", "unit": "V"}],
        "frf": {"df_hz": 2.0, "re": [0, 1, 10, 11, 100, 101, 110, 111],
                "im": [0, -1, -10, -11, -100, -101, -110, -111], "block_frames": 64},
        "transport_delay_samples": 2, "noise_seed": 7}"#;

    fn row(index: u32, role: ChannelRole, node: u32, direction: &str, units: Units) -> Channel {
        let mut c = Channel::new(index);
        c.enabled = true;
        c.role = role;
        c.units = units;
        c.analysis.node = Some(node);
        c.analysis.direction = direction.to_owned();
        c
    }

    fn table(rows: Vec<Channel>) -> ChannelTable {
        ChannelTable {
            channels: rows,
            ..ChannelTable::default()
        }
    }

    #[test]
    fn a_modal_plant_file_becomes_the_plant_it_describes() {
        let dir = folder("modal");
        let p = load(&dir, MODAL).unwrap();
        assert_eq!((p.name.as_str(), p.kind()), ("bracket", "modal"));
        assert_eq!((p.noise_rms, p.noise_seed), (0.002, DEFAULT_NOISE_SEED));
        assert_eq!(p.sha256, sha(MODAL));
        assert_eq!(p.outputs.len(), 3);
        assert_eq!(
            p.outputs[2],
            PlantRow {
                dof: "2Z+".into(),
                quantity: "force".into(),
                unit: "lbf".into()
            }
        );
        assert_eq!(p.drives[1].dof, "6Y-");
        let PlantModel::Modal(m) = &p.model else {
            panic!("not modal")
        };
        assert_eq!(
            (m.n_inputs, m.n_drives, m.transport_delay_samples),
            (3, 2, 3)
        );
        assert_eq!(m.modes[0].response, ModeResponse::Acceleration);
        assert_eq!(m.modes[1].response, ModeResponse::Bandpass);
        assert_eq!(m.modes[0].output_shape, vec![0.5, -0.25, 3.0]);
        assert_eq!(m.modes[0].input_shape, vec![1.0, 2.0]);
        assert!(matches!(
            m.discretization,
            Discretization::Fitted { taps: 9, delay: 4, band_hz } if band_hz == 2000.0
        ));
        let soft = m.softening.clone().unwrap();
        assert_eq!(
            (soft.modes, soft.fraction, soft.read_samples),
            (vec![0], 0.1, 4096)
        );
        // A relative log sits beside the plant file.
        assert_eq!(soft.log, Some(dir.join("soft.csv")));
        let said = p.to_json();
        assert_eq!(said["kind"], "modal");
        assert_eq!(
            said["outputs"][2],
            json!({"dof": "2Z+", "quantity": "force", "unit": "lbf"})
        );
        assert_eq!(
            said["drives"][0],
            json!({"dof": "5Z+", "quantity": "", "unit": "V"})
        );
        // The station says its plant softens, and a linear plant says nothing of it.
        assert_eq!(said["softening"], json!({"modes": 1, "fraction": 0.1}));
        let linear = MODAL.replace(
            r#""modes": [0], "reference_rms": [1e-6]"#,
            r#""modes": [], "reference_rms": []"#,
        );
        assert!(load(&dir, &linear)
            .unwrap()
            .to_json()
            .get("softening")
            .is_none());
        assert!(load(&dir, FRF)
            .unwrap()
            .to_json()
            .get("softening")
            .is_none());
        std::fs::remove_dir_all(&dir).ok();
    }

    /// The plants the analysis side builds from a shape set and a channel table, as
    /// it writes them, with that table's rows as it sends them and the simulator's
    /// own response to each plant on those rows
    /// (`schema/golden/plant_frf.json`). A table a plant was made from is one
    /// the plant goes on. The analysis side previews a plant's response with its own
    /// code, and its tests hold that code to these numbers, so what is previewed
    /// there is what is played here. Run with `HERTZFORGE_WRITE_GOLDEN_PLANT` set,
    /// this writes the numbers again.
    #[test]
    fn the_analysis_sides_plants_have_the_response_the_golden_holds() {
        let path =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/plant_frf.json");
        let mut golden: Value =
            serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
        let write = std::env::var_os("HERTZFORGE_WRITE_GOLDEN_PLANT").is_some();
        let dir = folder("golden");
        let cases = golden["cases"].as_object_mut().unwrap();
        assert!(!cases.is_empty(), "the golden holds no plant");
        for (name, case) in cases.iter_mut() {
            let p = load(&dir, &case["plant"].to_string()).unwrap();
            let table = crate::table::parse_rows(&case["channels"])
                .unwrap_or_else(|e| panic!("{name}: {e:?}"));
            let on_table = p
                .on_table(&table)
                .unwrap_or_else(|e| panic!("{name}: {e:?}"));
            let numbers = |key: &str| -> Vec<f64> {
                case[key]
                    .as_array()
                    .unwrap()
                    .iter()
                    .map(|v| v.as_f64().unwrap())
                    .collect()
            };
            let lines = numbers("lines_hz");
            let frf = on_table
                .model
                .analytic_frf_at(&lines, case["sample_rate"].as_f64().unwrap());
            let (n, outputs, drives) = frf.dims();
            let rows = |key: &str| case["plant"][key].as_array().unwrap().len();
            assert_eq!(
                (n, outputs, drives),
                (lines.len(), rows("outputs"), rows("drives")),
                "{name}"
            );
            assert!(n > 0, "{name}: no lines");
            let (mut re, mut im) = (Vec::new(), Vec::new());
            for k in 0..n {
                for h in frf.line(k) {
                    re.push(h.re);
                    im.push(h.im);
                }
            }
            if write {
                case["re"] = json!(re);
                case["im"] = json!(im);
                continue;
            }
            let (held_re, held_im) = (numbers("re"), numbers("im"));
            assert_eq!(held_re.len(), re.len(), "{name}");
            // A line the plant plays nothing on (below an FRF's first line, above its
            // last) holds only what rounding leaves of the largest response, and that
            // differs from one processor to the next: such a line is held to a
            // thousandth of the largest response, every other line to its own size.
            let peak = (0..re.len())
                .map(|e| re[e].hypot(im[e]))
                .fold(0.0, f64::max);
            for k in 0..n {
                let at = k * outputs * drives..(k + 1) * outputs * drives;
                let scale = at.clone().map(|e| re[e].hypot(im[e])).fold(0.0, f64::max);
                for e in at {
                    let off = (re[e] - held_re[e]).hypot(im[e] - held_im[e]);
                    assert!(
                        off <= 1e-12 * scale.max(1e-3 * peak),
                        "{name}: line {k} element {e} is off by {off}"
                    );
                }
            }
        }
        if write {
            let text = serde_json::to_string_pretty(&golden).unwrap() + "\n";
            std::fs::write(&path, text).unwrap();
        }
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn an_frf_plant_file_becomes_the_plant_it_describes() {
        let dir = folder("frf");
        let p = load(&dir, FRF).unwrap();
        assert_eq!((p.name.as_str(), p.kind()), ("measured", "frf"));
        assert_eq!((p.noise_rms, p.noise_seed), (DEFAULT_NOISE_RMS, 7));
        let PlantModel::Frf(f) = &p.model else {
            panic!("not an FRF")
        };
        assert_eq!(f.stack.dims(), (2, 2, 2));
        assert_eq!(
            (f.df_hz, f.block_frames, f.transport_delay_samples),
            (2.0, 64, 2)
        );
        assert_eq!(f.stack.get(1, 1, 0), C64::new(110.0, -110.0));
        assert_eq!(f.stack.get(0, 0, 1), C64::new(1.0, -1.0));
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_plant_file_that_is_wrong_is_refused_with_the_reason() {
        let dir = folder("refuses");
        let refused = |text: &str| load(&dir, text).unwrap_err();
        let short = MODAL.replace("[0.5, -0.25, 3.0]", "[0.5]");
        assert!(refused(&short).contains("mode 0 has 2 drive and 1 output"));
        assert!(refused(&MODAL.replace("\"modal\"", "\"jointed\"")).contains("\"jointed\""));
        assert!(refused(&MODAL.replace("\"noise_rms\"", "\"noise\"")).contains("\"noise\""));
        assert!(refused(&MODAL.replace("0.002", "-1.0")).contains("zero or more"));
        assert!(refused(&MODAL.replace("\"acceleration\"}", "\"velocity\"}")).contains("velocity"));
        assert!(
            refused(&MODAL.replace("[11, 12, 21, 22, 31, 32]", "[1, 2]"))
                .contains("\"residual\" has 2 values")
        );
        assert!(refused(&MODAL.replace("\"modes\": [0]", "\"modes\": [2]"))
            .contains("mode numbers, 0 to 1"));
        // Rows: none, one with no unit, two the same, two drives at one place.
        assert!(refused(&MODAL.replace("\"drives\"", "\"shakers\"")).contains("\"shakers\""));
        assert!(refused(&MODAL.replace(", \"unit\": \"lbf\"", "")).contains("needs \"unit\""));
        assert!(refused(&MODAL.replace("\"force\"", "\"acceleration\""))
            .contains("outputs rows 1 and 2 are both acceleration at 2Z+"));
        assert!(
            refused(&MODAL.replace("6Y-", "5Z+")).contains("drives rows 0 and 1 are both at 5Z+")
        );
        // A modal key in an FRF plant, and an FRF that is not whole lines.
        assert!(refused(&FRF.replace("\"noise_seed\": 7", "\"modes\": []")).contains("\"modes\""));
        assert!(
            refused(&FRF.replace("[0, 1, 10, 11, 100, 101, 110, 111]", "[0, 1, 10]"))
                .contains("3 real and 8 imaginary")
        );
        assert!(
            refused(&FRF.replace("\"block_frames\": 64", "\"block_frames\": 48"))
                .contains("power of two")
        );
        assert!(refused(&FRF.replace("\"df_hz\": 2.0", "\"df_hz\": 0")).contains("above zero"));
        // A missing file, and a file that is not the one named.
        let missing = PlantFile::load(&dir.join("none.json"), "00").unwrap_err();
        assert!(missing.contains("could not be read"));
        let path = dir.join("plant.json");
        std::fs::write(&path, MODAL).unwrap();
        let changed = PlantFile::load(&path, &sha(FRF)).unwrap_err();
        assert!(
            changed.contains(&sha(MODAL)) && changed.contains(&sha(FRF)),
            "{changed}"
        );
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_plant_goes_on_a_tables_rows_by_degree_of_freedom_in_the_tables_order() {
        let dir = folder("on-table");
        let p = load(&dir, MODAL).unwrap();
        // The table holds the outputs out of the plant's order, leaves one out, reads
        // one twice, skips a disabled row the plant does not have, and drives one of
        // the two drives.
        let mut off = row(9, ChannelRole::Monitor, 77, "X+", Units::AccelG);
        off.enabled = false;
        let mut force = row(2, ChannelRole::Monitor, 2, "Z+", Units::ForceLbf);
        force.analysis.channel_type = "force".into();
        let t = table(vec![
            force,
            row(3, ChannelRole::Control, 1, "X+", Units::AccelG),
            off,
            row(4, ChannelRole::Drive, 6, "Y-", Units::VoltageV),
            row(5, ChannelRole::Monitor, 1, "X+", Units::AccelG),
        ]);
        let given = p.on_table(&t).unwrap();
        assert_eq!(
            (given.name.as_str(), given.sha256.as_str()),
            ("bracket", p.sha256.as_str())
        );
        assert_eq!(
            (given.noise_rms, given.noise_seed),
            (0.002, DEFAULT_NOISE_SEED)
        );
        let PlantModel::Modal(m) = &given.model else {
            panic!("not modal")
        };
        assert_eq!((m.n_inputs, m.n_drives), (3, 1));
        assert_eq!(m.modes[0].output_shape, vec![3.0, 0.5, 0.5]);
        assert_eq!(m.modes[0].input_shape, vec![2.0]);
        assert_eq!(m.modes[1].output_shape, vec![0.7, 0.1, 0.1]);
        assert_eq!(m.modes[1].input_shape, vec![0.4]);
        assert_eq!(m.residual, vec![32.0, 12.0, 12.0]);
        // What is not by row is the file's.
        assert_eq!(m.transport_delay_samples, 3);
        assert!(m.softening.is_some());
        assert_eq!(m.modes[0].f_hz, 120.0);

        let f = load(&dir, FRF).unwrap();
        let t = table(vec![
            row(1, ChannelRole::Drive, 6, "Y-", Units::VoltageV),
            row(2, ChannelRole::Control, 2, "Z+", Units::AccelG),
            row(3, ChannelRole::Drive, 5, "Z+", Units::VoltageV),
        ]);
        let PlantModel::Frf(on) = f.on_table(&t).unwrap().model else {
            panic!("not an FRF")
        };
        assert_eq!(on.stack.dims(), (2, 1, 2));
        assert_eq!(on.stack.get(1, 0, 0), C64::new(111.0, -111.0));
        assert_eq!(on.stack.get(1, 0, 1), C64::new(110.0, -110.0));
        assert_eq!(on.stack.get(0, 0, 0), C64::new(11.0, -11.0));
        assert_eq!(
            (on.df_hz, on.block_frames, on.transport_delay_samples),
            (2.0, 64, 2)
        );
        std::fs::remove_dir_all(&dir).ok();
    }

    #[test]
    fn a_table_row_the_plant_cannot_place_is_refused_by_its_number() {
        let dir = folder("rows-refused");
        let p = load(&dir, MODAL).unwrap();
        let mut bare = row(1, ChannelRole::Control, 1, "X+", Units::AccelG);
        bare.analysis.node = None;
        let mut typed = row(6, ChannelRole::Monitor, 1, "X+", Units::AccelG);
        typed.analysis.channel_type = "strain".into();
        let t = table(vec![
            bare,
            row(2, ChannelRole::Control, 3, "X+", Units::AccelG),
            // Two plant outputs here, and the row names no type.
            row(3, ChannelRole::Control, 2, "Z+", Units::AccelG),
            row(
                4,
                ChannelRole::Control,
                1,
                "X+",
                Units::Custom("m/s**2".into()),
            ),
            // An output's place is not a drive's.
            row(5, ChannelRole::Drive, 1, "X+", Units::VoltageV),
            typed,
            row(7, ChannelRole::Drive, 5, "Z+", Units::VoltageV),
            row(8, ChannelRole::Drive, 5, "Z+", Units::VoltageV),
        ]);
        let errors = p.on_table(&t).unwrap_err();
        assert_eq!(
            errors,
            vec![
                "row 1 has no node and direction, and a structure's rows are found by them",
                "row 2 is at 3X+, and the structure has no output there",
                "row 3 is at 2Z+, where the structure has 2 outputs; set the row's type to the one \
                 it reads",
                "row 4 at 1X+ is in m/s**2 and the structure's output there is in g; the simulator \
                 reads a structure in its own units",
                "row 5 is at 1X+, and the structure has no drive there",
                "row 6 at 1X+ is strain, and the structure's output there is acceleration",
                "rows 7 and 8 are both drives at 5Z+, and the structure has one drive there",
            ]
        );
        std::fs::remove_dir_all(&dir).ok();
    }
}
