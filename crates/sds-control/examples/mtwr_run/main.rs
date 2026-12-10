//! The MIMO TWR benchmark runner: one case of the Open Benchmark Set through the shipped MIMO
//! TWR engine on the simulator, written to one run folder.
//!
//! ```text
//! cargo build --release -p sds-control --example mtwr_run
//! mtwr_run <case.json> --root <problem-root> --out <run-dir> [--record] [--write-model]
//!          [--ideal-frf]
//! ```
//!
//! The case (`mtwr-case/1`), the reference files (`mtwr-reference/1`) and the run folder
//! (`mtwr-run/1`) are described in `FORMAT_RUN.md` beside this file; the case's schema is
//! `mtwr-case-1.schema.json`.
//!
//! The engine is built and walked the way `sds_control::mimo_twr::law_check` walks it, over
//! the public API: the configuration is the control service's own reading of a MIMO TWR
//! configuration (`mimo_twr::config::parse`, every key at the protocol's default but those
//! the case sets) and passes the service's own check (`config::check`); the law is a
//! built-in resolved as the service resolves one; the engine identifies, predicts, plays
//! the ladder under its guards and judges every play. No law, estimator, cap, guard or rung
//! rule is re-implemented. What the runner adds: the station's amplifier (`drive_gain`), a
//! tap on the station that keeps the samples of the held-out gauges the law never sees,
//! and the readings of each play against the case's references (FORMAT_RUN.md, `plays`).
//! Under the `widened` guard it also answers a prediction hold (`judge_reachable` for each
//! held control) and gives the engine a drive 100 times smaller, so the engine's ceiling sits
//! further over it (FORMAT_RUN.md, `run.guard`). The law's factory is wrapped: it keeps the
//! model the law was given and the law's first drive, for `--write-model`'s file and the run
//! file's first-drive ratio (the engine's check, restated from the law math's public pieces),
//! and under `--ideal-frf` gives the law the structure's small-signal response in place of the
//! identification, the engine's own model left as measured.
//!
//! Exit status: 0 the run reached the end of its ladder (pass or not); 1 it ended any other
//! way (folder written); 2 the case was refused (nothing written).
#![recursion_limit = "512"]

mod structure;

use hertzforge_channel_table::{Channel, ChannelRole as TableRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::{PlantModel, SimBackend, SimConfig};
use hertzforge_mimo_twr::limits::MIN_TRUSTED_SHARE;
use hertzforge_mimo_twr::{
    HoldAnswer, HoldChoice, LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrEngine,
    MimoTwrLaw, MimoTwrLawFactory, Model, Outcome, OutputRule, Phase, PlayInputs, PlayOutputs,
    PlayRecord, PlayReport, ReferenceColumn, ReferenceSet, RestTaper, RunEnd, RunState, Setup,
    TripKind, BUILTIN_LAW_IDS,
};
use hertzforge_mimo_twr_laws as mtl;
use hertzforge_module_abi::StationClass;
use hertzforge_sdm::{MatrixStack, C64};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::Instant;

const USAGE: &str = "usage: mtwr_run <case.json> --root <problem-root> --out <run-dir> [--record] \
                     [--write-model] [--ideal-frf]";

/// The code this program was built from: `HF_BUILD_COMMIT` at build time.
const COMMIT: &str = match option_env!("HF_BUILD_COMMIT") {
    Some(c) => c,
    None => "unstated build",
};

/// The output a simulated station declares it keeps queued ahead of the play, frames: the
/// service's simulator station's, as the law check's stations declare it.
const COVER_FRAMES: u32 = sds_control::station::TWR_SIM_COVER_FRAMES;

/// The exposure reading's window and hop, frames, its floor (a window counts where the
/// reference's rms over it is at least this share of its rms over the section), and the
/// over-test line, dB (FORMAT_RUN.md, "Exposure").
const EXPOSURE_WINDOW: usize = 1024;
const EXPOSURE_HOP: usize = 512;
const EXPOSURE_FLOOR: f64 = 0.1;
const OVERTEST_DB: f64 = 3.0;

/// The setup's divergence count under the widened guard: in effect off (the count is
/// kept per rung, and a rung has at most 8 plays; the engine refuses 0).
const WIDENED_DIVERGENCE_PLAYS: u32 = 1000;

/// Under the widened guard the engine's drive is this many times smaller than the case's
/// (the station's amplifier this many times larger), and the identification's largest
/// drive this many times smaller, so the engine's 10 V ceiling, its largest, sits this many
/// times further over the drive than the case puts it: 60 dB over the case's 1 V with the
/// suite's drive gain. The testbed's widened guard has no ceiling; the engine's cannot be
/// raised past 10 V. Every drive the run file and the record give is in the case's volts.
const WIDENED_HEADROOM: f64 = 100.0;

/// Every input row's range, m/s^2: the simulator has no converter to overload, so the
/// range is set far over any response of the set (about 100 000 g) and the engine's input
/// overload check never acts on a benchmark run.
const INPUT_RANGE: f64 = 1.0e6;

/// Units every structure output and reference is in.
const UNITS: &str = "m/s**2";

// ---------------------------------------------------------------------------------------
// Refusals and strict JSON reading.
// ---------------------------------------------------------------------------------------

/// Why a case was refused (exit 2, nothing written).
#[derive(Debug, Clone, PartialEq)]
struct Refused(String);

impl std::fmt::Display for Refused {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}

fn no(msg: impl Into<String>) -> Refused {
    Refused(msg.into())
}

type Obj = Map<String, Value>;

fn obj<'a>(v: &'a Value, what: &str) -> Result<&'a Obj, Refused> {
    v.as_object()
        .ok_or_else(|| no(format!("{what} must be an object")))
}
fn only(o: &Obj, allowed: &[&str], what: &str) -> Result<(), Refused> {
    match o.keys().find(|k| !allowed.contains(&k.as_str())) {
        Some(k) => Err(no(format!("{what}: unknown key \"{k}\""))),
        None => Ok(()),
    }
}
fn present<'a>(o: &'a Obj, k: &str) -> Option<&'a Value> {
    match o.get(k) {
        None | Some(Value::Null) => None,
        Some(v) => Some(v),
    }
}
fn opt_f64(o: &Obj, k: &str, what: &str) -> Result<Option<f64>, Refused> {
    match present(o, k) {
        None => Ok(None),
        Some(v) => v
            .as_f64()
            .filter(|x| x.is_finite())
            .map(Some)
            .ok_or_else(|| no(format!("{what}.{k} must be a finite number"))),
    }
}
fn opt_u64(o: &Obj, k: &str, what: &str) -> Result<Option<u64>, Refused> {
    match present(o, k) {
        None => Ok(None),
        Some(v) => v
            .as_u64()
            .map(Some)
            .ok_or_else(|| no(format!("{what}.{k} must be a whole number of at least 0"))),
    }
}
fn opt_str<'a>(o: &'a Obj, k: &str, what: &str) -> Result<Option<&'a str>, Refused> {
    match present(o, k) {
        None => Ok(None),
        Some(v) => v
            .as_str()
            .map(Some)
            .ok_or_else(|| no(format!("{what}.{k} must be a string"))),
    }
}
fn opt_bool(o: &Obj, k: &str, what: &str) -> Result<Option<bool>, Refused> {
    match present(o, k) {
        None => Ok(None),
        Some(v) => v
            .as_bool()
            .map(Some)
            .ok_or_else(|| no(format!("{what}.{k} must be true or false"))),
    }
}
fn f64_list(v: &Value, what: &str) -> Result<Vec<f64>, Refused> {
    v.as_array()
        .ok_or_else(|| no(format!("{what} must be a list")))?
        .iter()
        .map(|x| {
            x.as_f64()
                .filter(|x| x.is_finite())
                .ok_or_else(|| no(format!("{what} holds a value that is not a finite number")))
        })
        .collect()
}
fn str_list(v: &Value, what: &str) -> Result<Vec<String>, Refused> {
    let names: Vec<String> = v
        .as_array()
        .ok_or_else(|| no(format!("{what} must be a list")))?
        .iter()
        .map(|x| {
            x.as_str()
                .filter(|s| !s.is_empty())
                .map(str::to_owned)
                .ok_or_else(|| no(format!("{what} holds a value that is not a name")))
        })
        .collect::<Result<_, _>>()?;
    for (i, n) in names.iter().enumerate() {
        if names[..i].contains(n) {
            return Err(no(format!("{what} names {n} twice")));
        }
    }
    Ok(names)
}
fn sha256_hex(bytes: &[u8]) -> String {
    Sha256::digest(bytes)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}
fn is_hex64(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
/// A path of the case, relative to its base: no absolute path, no parent step.
fn relpath(s: &str, what: &str) -> Result<PathBuf, Refused> {
    let p = Path::new(s);
    if s.is_empty()
        || p.is_absolute()
        || s.starts_with('~')
        || p.components()
            .any(|c| !matches!(c, std::path::Component::Normal(_)))
    {
        return Err(no(format!(
            "{what} must be a path relative to the root, with no \"..\" (got \"{s}\")"
        )));
    }
    Ok(p.to_path_buf())
}

// ---------------------------------------------------------------------------------------
// The case.
// ---------------------------------------------------------------------------------------

/// A file the case names: its path and its SHA-256.
#[derive(Debug, Clone, PartialEq)]
struct FileRef {
    file: String,
    sha256: String,
}

impl FileRef {
    fn json(&self) -> Value {
        json!({"file": self.file, "sha256": self.sha256})
    }
}

fn file_ref(v: &Value, what: &str) -> Result<FileRef, Refused> {
    let o = obj(v, what)?;
    only(o, &["file", "sha256"], what)?;
    let file = opt_str(o, "file", what)?.ok_or_else(|| no(format!("{what}.file is required")))?;
    relpath(file, &format!("{what}.file"))?;
    let sha256 =
        opt_str(o, "sha256", what)?.ok_or_else(|| no(format!("{what}.sha256 is required")))?;
    if !is_hex64(sha256) {
        return Err(no(format!("{what}.sha256 must be 64 lowercase hex digits")));
    }
    Ok(FileRef {
        file: file.into(),
        sha256: sha256.into(),
    })
}

/// The protective settings (FORMAT_RUN.md, `run.guard`).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Guard {
    Widened,
    Default,
}

impl Guard {
    /// The case's volts per engine volt ([`WIDENED_HEADROOM`]).
    fn headroom(self) -> f64 {
        match self {
            Guard::Widened => WIDENED_HEADROOM,
            Guard::Default => 1.0,
        }
    }
    fn name(self) -> &'static str {
        match self {
            Guard::Widened => "widened",
            Guard::Default => "default",
        }
    }
}

#[derive(Debug, Clone, PartialEq)]
struct Case {
    case_id: String,
    structure: FileRef,
    controls: Option<Vec<String>>,
    held_out: Option<Vec<String>>,
    fs_hz: f64,
    record_len: usize,
    section: (usize, usize),
    band_hz: (f64, f64),
    drive_gain: f64,
    reference: FileRef,
    judge: Option<FileRef>,
    held_out_reference: Option<FileRef>,
    law_id: String,
    law_params: Obj,
    guard: Guard,
    rungs_db: Vec<f64>,
    max_plays: u64,
    rung_rule: String,
    level_rule: String,
    judge_reachable: bool,
    noise_rms: f64,
    noise_seed: u64,
}

/// Read a case: every key known, every value of its kind and in range, the law a built-in
/// and its parameters ones it declares. Files are not read here.
fn parse_case(v: &Value) -> Result<Case, Refused> {
    let o = obj(v, "the case")?;
    match o.get("schema").and_then(Value::as_str) {
        Some("mtwr-case/1") => {}
        Some(s) => return Err(no(format!("the case's schema is \"{s}\", not mtwr-case/1"))),
        None => return Err(no("the case has no schema (\"mtwr-case/1\")")),
    }
    only(
        o,
        &[
            "schema",
            "case_id",
            "structure",
            "controls",
            "held_out",
            "grid",
            "band_hz",
            "drive_gain",
            "reference",
            "judge_reference",
            "held_out_reference",
            "run",
        ],
        "the case",
    )?;
    let case_id = opt_str(o, "case_id", "the case")?
        .filter(|s| !s.is_empty())
        .ok_or_else(|| no("the case's case_id is required"))?
        .to_owned();
    let structure = file_ref(
        present(o, "structure").ok_or_else(|| no("the case's structure is required"))?,
        "structure",
    )?;
    let controls = present(o, "controls")
        .map(|v| str_list(v, "controls"))
        .transpose()?;
    if controls.as_ref().is_some_and(|c| c.is_empty()) {
        return Err(no("controls must name at least one output"));
    }
    let held_out = present(o, "held_out")
        .map(|v| str_list(v, "held_out"))
        .transpose()?;
    if let (Some(c), Some(h)) = (&controls, &held_out) {
        if let Some(n) = h.iter().find(|n| c.contains(n)) {
            return Err(no(format!(
                "the held-out gauge {n} is also a control: a held-out gauge is one the law \
                 never sees"
            )));
        }
    }
    let (mut fs_hz, mut record_len, mut section) = (8192.0, 131_072usize, (512usize, 129_024usize));
    if let Some(g) = present(o, "grid") {
        let g = obj(g, "grid")?;
        only(g, &["fs_hz", "record_len", "section"], "grid")?;
        if let Some(f) = opt_f64(g, "fs_hz", "grid")? {
            if f <= 0.0 {
                return Err(no("grid.fs_hz must be above 0"));
            }
            fs_hz = f;
        }
        if let Some(n) = opt_u64(g, "record_len", "grid")? {
            record_len = n as usize;
        }
        if let Some(s) = present(g, "section") {
            let s = f64_list(s, "grid.section")?;
            if s.len() != 2 || s.iter().any(|x| *x < 0.0 || x.fract() != 0.0) {
                return Err(no(
                    "grid.section must be [start, frames], two whole numbers",
                ));
            }
            section = (s[0] as usize, s[1] as usize);
        }
    }
    if record_len < 2
        || !record_len.is_power_of_two()
        || record_len > hertzforge_mimo_twr::MAX_RECORD_LEN
    {
        return Err(no(format!(
            "grid.record_len is {record_len}: a power of two from 2 to {}",
            hertzforge_mimo_twr::MAX_RECORD_LEN
        )));
    }
    if section.1 < EXPOSURE_WINDOW || section.0 + section.1 > record_len {
        return Err(no(format!(
            "grid.section [{}, {}] must lie inside the record of {record_len} frames and hold \
             at least {EXPOSURE_WINDOW} frames",
            section.0, section.1
        )));
    }
    let band_hz = match present(o, "band_hz") {
        None => (20.0, 2000.0),
        Some(b) => {
            let b = f64_list(b, "band_hz")?;
            if b.len() != 2 || !(b[0] >= 0.0 && b[0] < b[1] && b[1] <= fs_hz / 2.0) {
                return Err(no(
                    "band_hz must be [lo, hi], 0 <= lo < hi <= half the rate",
                ));
            }
            (b[0], b[1])
        }
    };
    let drive_gain = opt_f64(o, "drive_gain", "the case")?.unwrap_or(1.0);
    if drive_gain <= 0.0 {
        return Err(no("drive_gain must be above 0"));
    }
    let reference = file_ref(
        present(o, "reference").ok_or_else(|| no("the case's reference is required"))?,
        "reference",
    )?;
    let judge = present(o, "judge_reference")
        .map(|v| file_ref(v, "judge_reference"))
        .transpose()?;
    let held_out_reference = present(o, "held_out_reference")
        .map(|v| file_ref(v, "held_out_reference"))
        .transpose()?;
    let run = obj(
        present(o, "run").ok_or_else(|| no("the case's run is required"))?,
        "run",
    )?;
    only(
        run,
        &[
            "law",
            "guard",
            "ladder",
            "identification",
            "judge_reachable",
            "noise",
        ],
        "run",
    )?;
    let law = obj(
        present(run, "law").ok_or_else(|| no("run.law is required"))?,
        "run.law",
    )?;
    only(law, &["id", "params"], "run.law")?;
    let law_id = opt_str(law, "id", "run.law")?
        .ok_or_else(|| no("run.law.id is required"))?
        .to_owned();
    if !BUILTIN_LAW_IDS.contains(&law_id.as_str()) {
        return Err(no(format!(
            "run.law.id \"{law_id}\" is not a built-in MIMO TWR law ({})",
            BUILTIN_LAW_IDS.join(", ")
        )));
    }
    let law_params = match present(law, "params") {
        None => Obj::new(),
        Some(p) => obj(p, "run.law.params")?.clone(),
    };
    // The parameters against the law's declaration, as the service checks a setup's.
    let decl = mtl::choice::builtin_decl(&law_id)
        .ok_or_else(|| no(format!("no built-in law {law_id}")))?;
    let facts = mtl::facts::builtin_facts(decl);
    sds_control::mimo_twr::laws::check_params(&facts, &law_params)
        .map_err(|e| no(format!("run.law.params: {e}")))?;
    let params = sds_control::mimo::adapter::params_of(&facts.params, &law_params);
    mtl::choice::builtin_factory(&law_id, &params)
        .map_err(|e| no(format!("run.law.params: {e}")))?;
    let guard = match opt_str(run, "guard", "run")? {
        Some("widened") => Guard::Widened,
        Some("default") => Guard::Default,
        Some(g) => return Err(no(format!("run.guard \"{g}\" is not widened or default"))),
        None => return Err(no("run.guard is required (widened or default)")),
    };
    let mut rungs_db = hertzforge_mimo_twr::limits::DEFAULT_LADDER_DB.to_vec();
    let mut max_plays = hertzforge_mimo_twr::limits::MAX_PLAYS_PER_RUNG as u64;
    let mut rung_rule = hertzforge_mimo_twr::DEFAULT_RUNG_RULE.as_str().to_owned();
    if let Some(l) = present(run, "ladder") {
        let l = obj(l, "run.ladder")?;
        only(
            l,
            &["rungs_db", "max_plays_per_rung", "rung_rule"],
            "run.ladder",
        )?;
        if let Some(r) = present(l, "rungs_db") {
            rungs_db = f64_list(r, "run.ladder.rungs_db")?;
            if rungs_db.is_empty()
                || rungs_db.windows(2).any(|w| w[1] <= w[0])
                || *rungs_db.last().expect("not empty") != 0.0
            {
                return Err(no("run.ladder.rungs_db must rise and end at 0 dB"));
            }
        }
        if let Some(m) = opt_u64(l, "max_plays_per_rung", "run.ladder")? {
            if !(1..=hertzforge_mimo_twr::limits::MAX_PLAYS_PER_RUNG as u64).contains(&m) {
                return Err(no(format!(
                    "run.ladder.max_plays_per_rung is {m}: 1 to {}",
                    hertzforge_mimo_twr::limits::MAX_PLAYS_PER_RUNG
                )));
            }
            max_plays = m;
        }
        if let Some(r) = opt_str(l, "rung_rule", "run.ladder")? {
            if !["when_settled", "on_pass"].contains(&r) {
                return Err(no(format!(
                    "run.ladder.rung_rule \"{r}\" is not when_settled or on_pass"
                )));
            }
            rung_rule = r.into();
        }
    }
    let mut level_rule = hertzforge_mimo_twr::DEFAULT_LEVEL_RULE.as_str().to_owned();
    if let Some(i) = present(run, "identification") {
        let i = obj(i, "run.identification")?;
        only(i, &["level_rule"], "run.identification")?;
        if let Some(r) = opt_str(i, "level_rule", "run.identification")? {
            if !["first_rung_drive", "under_reference"].contains(&r) {
                return Err(no(format!(
                    "run.identification.level_rule \"{r}\" is not first_rung_drive or \
                     under_reference"
                )));
            }
            level_rule = r.into();
        }
    }
    let judge_reachable = opt_bool(run, "judge_reachable", "run")?.unwrap_or(judge.is_some());
    let (mut noise_rms, mut noise_seed) = (0.0, 11u64);
    if let Some(n) = present(run, "noise") {
        let n = obj(n, "run.noise")?;
        only(n, &["rms", "seed"], "run.noise")?;
        if let Some(r) = opt_f64(n, "rms", "run.noise")? {
            if r < 0.0 {
                return Err(no("run.noise.rms must be 0 or more"));
            }
            noise_rms = r;
        }
        if let Some(s) = opt_u64(n, "seed", "run.noise")? {
            noise_seed = s;
        }
    }
    Ok(Case {
        case_id,
        structure,
        controls,
        held_out,
        fs_hz,
        record_len,
        section,
        band_hz,
        drive_gain,
        reference,
        judge,
        held_out_reference,
        law_id,
        law_params,
        guard,
        rungs_db,
        max_plays,
        rung_rule,
        level_rule,
        judge_reachable,
        noise_rms,
        noise_seed,
    })
}

// ---------------------------------------------------------------------------------------
// References.
// ---------------------------------------------------------------------------------------

/// A reference as read: its samples, `channels x frames`, and the SHA-256 of its data file.
struct Reference {
    data_sha256: String,
    samples: Vec<f64>,
}

/// Read the `mtwr-reference/1` header `r` (relative to `root`), checked by its SHA-256, and
/// its data, checked by the header's; refused unless its channels are `channels`, its rate
/// `fs_hz` and its frames `frames`.
fn read_reference(
    root: &Path,
    r: &FileRef,
    what: &str,
    channels: &[String],
    fs_hz: f64,
    frames: usize,
) -> Result<Reference, Refused> {
    let path = root.join(relpath(&r.file, what)?);
    let bytes = std::fs::read(&path).map_err(|e| no(format!("{what} {}: {e}", r.file)))?;
    let got = sha256_hex(&bytes);
    if got != r.sha256 {
        return Err(no(format!(
            "{what} {}: its SHA-256 is {got}, the case says {}",
            r.file, r.sha256
        )));
    }
    let v: Value =
        serde_json::from_slice(&bytes).map_err(|e| no(format!("{what} {}: {e}", r.file)))?;
    let o = obj(&v, what)?;
    match o.get("schema").and_then(Value::as_str) {
        Some("mtwr-reference/1") => {}
        _ => {
            return Err(no(format!(
                "{what} {}: the schema is not mtwr-reference/1",
                r.file
            )))
        }
    }
    only(
        o,
        &["schema", "channels", "fs_hz", "frames", "units", "data"],
        what,
    )?;
    let names = str_list(
        present(o, "channels").ok_or_else(|| no(format!("{what}: no channels")))?,
        &format!("{what}.channels"),
    )?;
    if names != channels {
        return Err(no(format!(
            "{what}: its channels {names:?} are not the case's {channels:?} in order"
        )));
    }
    let f = opt_f64(o, "fs_hz", what)?.ok_or_else(|| no(format!("{what}: no fs_hz")))?;
    if (f - fs_hz).abs() > 1e-9 * fs_hz {
        return Err(no(format!(
            "{what}: its rate is {f} Hz, the grid's {fs_hz} Hz"
        )));
    }
    let n = opt_u64(o, "frames", what)?.ok_or_else(|| no(format!("{what}: no frames")))? as usize;
    if n != frames {
        return Err(no(format!(
            "{what}: it holds {n} frames a channel, the record is {frames}"
        )));
    }
    match opt_str(o, "units", what)? {
        Some(UNITS) => {}
        u => {
            return Err(no(format!(
                "{what}: its units are {u:?}, not {UNITS} (the structures' outputs)"
            )))
        }
    }
    let d = obj(
        present(o, "data").ok_or_else(|| no(format!("{what}: no data")))?,
        &format!("{what}.data"),
    )?;
    let dref = file_ref(&Value::Object(d.clone()), &format!("{what}.data"))?;
    let dpath = path
        .parent()
        .unwrap_or(Path::new(""))
        .join(relpath(&dref.file, &format!("{what}.data.file"))?);
    let raw = std::fs::read(&dpath).map_err(|e| no(format!("{what} data {}: {e}", dref.file)))?;
    let got = sha256_hex(&raw);
    if got != dref.sha256 {
        return Err(no(format!(
            "{what} data {}: its SHA-256 is {got}, the header says {}",
            dref.file, dref.sha256
        )));
    }
    if raw.len() != 8 * channels.len() * frames {
        return Err(no(format!(
            "{what} data {}: {} bytes, not 8 x {} channels x {frames} frames",
            dref.file,
            raw.len(),
            channels.len()
        )));
    }
    let samples: Vec<f64> = raw
        .as_chunks::<8>()
        .0
        .iter()
        .map(|b| f64::from_le_bytes(*b))
        .collect();
    if samples.iter().any(|x| !x.is_finite()) {
        return Err(no(format!(
            "{what} data {}: a value is not finite",
            dref.file
        )));
    }
    Ok(Reference {
        data_sha256: dref.sha256,
        samples,
    })
}

// ---------------------------------------------------------------------------------------
// Readings.
// ---------------------------------------------------------------------------------------

fn mean(x: &[f64]) -> f64 {
    x.iter().sum::<f64>() / x.len().max(1) as f64
}

/// The rms of `x` about its mean.
fn rms_about_mean(x: &[f64]) -> f64 {
    let m = mean(x);
    (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// Each row's rms error about the means of `y` (rows of `n`, divided by `scale`) against
/// `r` (rows of `n`), percent of `r`'s rms about its mean; and the energy-weighted global
/// error, percent (FORMAT_RUN.md, `rms_error_pct`, `global_rms_error_pct`).
fn errors_pct(r: &[f64], y: &[f64], n: usize, scale: f64) -> (Vec<f64>, f64) {
    let (mut num, mut den) = (0.0, 0.0);
    let per = r
        .chunks(n)
        .zip(y.chunks(n))
        .map(|(r, y)| {
            let e: Vec<f64> = r.iter().zip(y).map(|(a, b)| a - b / scale).collect();
            let (er, rr) = (rms_about_mean(&e), rms_about_mean(r));
            num += er * er;
            den += rr * rr;
            if rr > 0.0 {
                100.0 * er / rr
            } else {
                f64::NAN
            }
        })
        .collect();
    let glob = if den > 0.0 {
        100.0 * (num / den).sqrt()
    } else {
        f64::NAN
    };
    (per, glob)
}

fn rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// The exposure of one channel (FORMAT_RUN.md, "Exposure"): the response `x` at its rung
/// against the full-level reference `r`, both over the section: the largest short-time rms
/// ratio over the counted windows, and the peak ratio, dB.
fn exposure(r: &[f64], x: &[f64]) -> (f64, f64) {
    let floor = EXPOSURE_FLOOR * rms(r);
    let mut st = f64::NEG_INFINITY;
    let mut a = 0;
    while a + EXPOSURE_WINDOW <= r.len() {
        let rw = rms(&r[a..a + EXPOSURE_WINDOW]);
        if rw >= floor && rw > 0.0 {
            let xw = rms(&x[a..a + EXPOSURE_WINDOW]);
            st = st.max(20.0 * (xw / rw).log10());
        }
        a += EXPOSURE_HOP;
    }
    let pk = |v: &[f64]| v.iter().fold(0.0f64, |m, s| m.max(s.abs()));
    (st, 20.0 * (pk(x) / pk(r)).log10())
}

/// The exposure of every row (rows of `n`), over the section.
fn exposures(r: &[f64], x: &[f64], n: usize, section: (usize, usize)) -> (Vec<f64>, Vec<f64>) {
    let (a, b) = (section.0, section.0 + section.1);
    r.chunks(n)
        .zip(x.chunks(n))
        .map(|(r, x)| exposure(&r[a..b], &x[a..b]))
        .unzip()
}

/// A number rounded to 9 significant digits, or null when it is not finite.
fn n9(x: f64) -> Value {
    if !x.is_finite() {
        return Value::Null;
    }
    if x == 0.0 {
        return json!(0.0);
    }
    json!(format!("{x:.8e}")
        .parse::<f64>()
        .expect("a formatted number"))
}
fn n9s(xs: impl IntoIterator<Item = f64>) -> Value {
    Value::Array(xs.into_iter().map(n9).collect())
}
fn max_of(xs: &[f64]) -> f64 {
    xs.iter().fold(f64::NEG_INFINITY, |m, v| {
        if v.is_nan() || m.is_nan() {
            f64::NAN
        } else {
            m.max(*v)
        }
    })
}

// ---------------------------------------------------------------------------------------
// The station: the simulator, its amplifier, and the tap that keeps what it read.
// ---------------------------------------------------------------------------------------

/// Every sample the station has read since the tap was last emptied, interleaved.
#[derive(Default)]
struct Tap {
    channels: usize,
    samples: Vec<f32>,
}

/// The station handed to the engine.
struct Station {
    sim: SimBackend,
    /// The amplifier (`drive_gain`): every drive sample the engine writes is multiplied by
    /// it before the structure plays it.
    gain: f64,
    gbuf: Vec<f32>,
    tap: Arc<Mutex<Tap>>,
}

impl Backend for Station {
    fn caps(&self) -> Caps {
        self.sim.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.sim.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.sim.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.sim.take_warnings()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        let a = self.sim.configure(table, acq)?;
        let mut t = self.tap.lock().expect("tap");
        t.samples.clear();
        t.channels = 0;
        Ok(a)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.sim.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.sim.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.sim.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let got = self.sim.read_input(out)?;
        if let InputRead::Frames(n) = got {
            if let Some(channels) = out.len().checked_div(n) {
                let mut t = self.tap.lock().expect("tap");
                t.channels = channels;
                let k = channels * n;
                t.samples.extend_from_slice(&out[..k]);
            }
        }
        Ok(got)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        if self.gain == 1.0 {
            return self.sim.write_drive(drive);
        }
        self.gbuf.clear();
        self.gbuf
            .extend(drive.iter().map(|&v| (v as f64 * self.gain) as f32));
        self.sim.write_drive(&self.gbuf)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.sim.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.sim.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.sim.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.sim.emergency_stop()
    }
}

/// The station a run of `r` plays on: the simulator on the case's structure, behind the
/// amplifier, its inputs copied to `tap`.
fn station_of(r: &Resolved, tap: Arc<Mutex<Tap>>) -> Station {
    let c = &r.case;
    let (nc, nh, nd) = (r.controls.len(), r.held_out.len(), r.st.drive_names.len());
    let sim = SimConfig::new()
        .sample_rate_hz(c.fs_hz)
        .noise_level(c.noise_rms)
        .seed(c.noise_seed)
        .shared_clock(true)
        .max_input_channels((nc + nh) as u32)
        .max_output_channels(nd as u32)
        .plant(r.plant.clone())
        .min_lookahead_frames(COVER_FRAMES)
        .build();
    Station {
        sim,
        gain: c.drive_gain * c.guard.headroom(),
        gbuf: Vec::new(),
        tap,
    }
}

/// The held-out gauges' samples of the play `rec` in the tap's copy `tap` (`channels`
/// interleaved, the controls the first `nc`, the gauges the next `nh`): the one offset at
/// which every control's samples equal the record's, and the gauges there, `nh x n`.
fn held_out_of(
    tap: &[f32],
    channels: usize,
    rec: &PlayRecord,
    nh: usize,
) -> Result<Vec<f64>, String> {
    let n = rec.record_len;
    let nc = rec.control_ids.len();
    if channels < nc + nh || channels == 0 {
        return Err(format!(
            "the station read {channels} channels, not {nc} controls and {nh} gauges"
        ));
    }
    let frames = tap.len() / channels;
    if frames < n {
        return Err(format!(
            "the station's copy holds {frames} frames, fewer than the record's {n}"
        ));
    }
    // The control sample of largest size anchors the search.
    let c0 = &rec.controls[..n];
    let (k, v) =
        c0.iter().enumerate().fold(
            (0, 0.0f64),
            |b, (i, x)| if x.abs() > b.1.abs() { (i, *x) } else { b },
        );
    if v == 0.0 {
        return Err("the play's first control is all zero".into());
    }
    let mut found = Vec::new();
    for j in k..=(frames - n + k) {
        if tap[j * channels] as f64 != v {
            continue;
        }
        let o = j - k;
        let all = (0..nc)
            .all(|c| (0..n).all(|i| tap[(o + i) * channels + c] as f64 == rec.controls[c * n + i]));
        if all {
            found.push(o);
        }
    }
    match found.as_slice() {
        [o] => Ok((0..nh)
            .flat_map(|h| (0..n).map(move |i| (h, i)))
            .map(|(h, i)| tap[(o + i) * channels + nc + h] as f64)
            .collect()),
        [] => Err("no offset of the station's copy equals the play's control record".into()),
        _ => Err(format!(
            "{} offsets of the station's copy equal the play's control record",
            found.len()
        )),
    }
}

// ---------------------------------------------------------------------------------------
// The run.
// ---------------------------------------------------------------------------------------

/// Everything resolved from a case and its files before anything runs.
struct Resolved {
    case: Case,
    case_sha256: String,
    case_echo: Value,
    st: structure::Structure,
    structure_sha256: String,
    controls: Vec<String>,
    held_out: Vec<String>,
    reference: Reference,
    judge: Option<Reference>,
    held_out_reference: Option<Reference>,
    plant: PlantModel,
}

fn rows_of(st: &structure::Structure, names: &[String], what: &str) -> Result<Vec<usize>, Refused> {
    names
        .iter()
        .map(|n| {
            st.names
                .iter()
                .position(|x| x == n)
                .ok_or_else(|| no(format!("{what} {n} is not an output of the structure")))
        })
        .collect()
}

/// Resolve `case_bytes` against `root`: the case read, the structure checked by its
/// SHA-256, the controls and gauges found, the references read and checked.
fn resolve(case_bytes: &[u8], root: &Path) -> Result<Resolved, Refused> {
    let v: Value = serde_json::from_slice(case_bytes).map_err(|e| no(format!("the case: {e}")))?;
    let case = parse_case(&v)?;
    let sp = root.join(relpath(&case.structure.file, "structure.file")?);
    let sbytes =
        std::fs::read(&sp).map_err(|e| no(format!("structure {}: {e}", case.structure.file)))?;
    let structure_sha256 = sha256_hex(&sbytes);
    if structure_sha256 != case.structure.sha256 {
        return Err(no(format!(
            "structure {}: its SHA-256 is {structure_sha256}, the case says {}",
            case.structure.file, case.structure.sha256
        )));
    }
    let st = structure::load_structure(&sbytes).map_err(no)?;
    let by_role = |role: &str| -> Vec<String> {
        st.names
            .iter()
            .zip(&st.roles)
            .filter(|(_, r)| r.as_str() == role)
            .map(|(n, _)| n.clone())
            .collect()
    };
    let controls = case.controls.clone().unwrap_or_else(|| by_role("control"));
    let held_out = case.held_out.clone().unwrap_or_else(|| by_role("held_out"));
    if controls.is_empty() {
        return Err(no("the structure has no output with role control"));
    }
    if let Some(n) = held_out.iter().find(|n| controls.contains(n)) {
        return Err(no(format!(
            "the held-out gauge {n} is also a control: a held-out gauge is one the law never \
             sees"
        )));
    }
    let control_rows = rows_of(&st, &controls, "the control")?;
    let held_out_rows = rows_of(&st, &held_out, "the held-out gauge")?;
    let (fs, n) = (case.fs_hz, case.record_len);
    let reference = read_reference(root, &case.reference, "reference", &controls, fs, n)?;
    let judge = case
        .judge
        .as_ref()
        .map(|j| read_reference(root, j, "judge_reference", &controls, fs, n))
        .transpose()?;
    let held_out_reference = match (&case.held_out_reference, held_out.is_empty()) {
        (Some(h), _) => Some(read_reference(
            root,
            h,
            "held_out_reference",
            &held_out,
            fs,
            n,
        )?),
        (None, true) => None,
        (None, false) => {
            return Err(no(
                "held_out_reference is required when the case has held-out gauges",
            ))
        }
    };
    let rows: Vec<usize> = control_rows.iter().chain(&held_out_rows).copied().collect();
    let rs = structure::runner_structure(&st, &rows).map_err(no)?;
    let plant = if st.kind == "jointed" {
        PlantModel::Jointed(plant_of(&rs)?)
    } else {
        PlantModel::Modal(structure::modal_plant_of(&rs).map_err(no)?)
    };
    let mut case_echo = case_json(&case);
    case_echo["controls"] = json!(controls);
    case_echo["held_out"] = json!(held_out);
    Ok(Resolved {
        case_sha256: sha256_hex(case_bytes),
        case,
        case_echo,
        st,
        structure_sha256,
        controls,
        held_out,
        reference,
        judge,
        held_out_reference,
        plant,
    })
}

/// The jointed structure in the player's keys as the simulator's plant: the shared loader
/// (`common/obs_structure.rs`), which ends the program on a malformed structure, guarded so
/// a malformed structure is refused here first by the keys it needs.
fn plant_of(rs: &Value) -> Result<hertzforge_hal_sim::JointedPlant, Refused> {
    let o = rs
        .as_object()
        .ok_or_else(|| no("the structure is not an object"))?;
    Ok(obs_structure::plant_of(o))
}

#[allow(dead_code)]
#[path = "../common/obs_structure.rs"]
mod obs_structure;

fn case_json(c: &Case) -> Value {
    json!({
        "schema": "mtwr-case/1",
        "case_id": c.case_id,
        "structure": c.structure.json(),
        "controls": c.controls,
        "held_out": c.held_out,
        "grid": {"fs_hz": c.fs_hz, "record_len": c.record_len, "section": [c.section.0, c.section.1]},
        "band_hz": [c.band_hz.0, c.band_hz.1],
        "drive_gain": c.drive_gain,
        "reference": c.reference.json(),
        "judge_reference": c.judge.as_ref().map(FileRef::json),
        "held_out_reference": c.held_out_reference.as_ref().map(FileRef::json),
        "run": {
            "law": {"id": c.law_id, "params": c.law_params},
            "guard": c.guard.name(),
            "ladder": {"rungs_db": c.rungs_db, "max_plays_per_rung": c.max_plays,
                       "rung_rule": c.rung_rule},
            "identification": {"level_rule": c.level_rule},
            "judge_reachable": c.judge_reachable,
            "noise": {"rms": c.noise_rms, "seed": c.noise_seed},
        },
    })
}

/// The station's channel table: the controls (control rows), the held-out gauges
/// (monitor rows), then the drives; each row's index its place.
fn table(nc: usize, nh: usize, nd: usize) -> ChannelTable {
    let mut t = ChannelTable::new();
    for i in 0..nc + nh {
        let mut c = Channel::new(i as u32);
        c.role = if i < nc {
            TableRole::Control
        } else {
            TableRole::Monitor
        };
        c.units = Units::Custom(UNITS.into());
        c.range_max = INPUT_RANGE;
        t.channels.push(c);
    }
    for d in 0..nd {
        let mut c = Channel::new((nc + nh + d) as u32);
        c.role = TableRole::Drive;
        c.units = Units::VoltageV;
        t.channels.push(c);
    }
    t
}

/// The MIMO TWR configuration of a case, as the protocol's JSON: every key the case does
/// not set is left to the protocol's default (`mimo_twr::config::defaults`).
fn config_json(r: &Resolved, ref_sha256: &str) -> Value {
    let c = &r.case;
    let (nc, nh, nd) = (r.controls.len(), r.held_out.len(), r.st.drive_names.len());
    let mut channels = Vec::new();
    for i in 0..nc {
        channels.push(json!({"channel": i.to_string(), "role": "control"}));
    }
    for h in 0..nh {
        channels.push(json!({"channel": (nc + h).to_string(), "role": "monitor"}));
    }
    for d in 0..nd {
        channels.push(json!({"channel": (nc + nh + d).to_string(), "role": "drive"}));
    }
    let mut cfg = json!({
        "title": c.case_id,
        "fs_hz": c.fs_hz,
        "channels": channels,
        "reference": {
            "sha256": ref_sha256,
            "columns": r.controls.iter().enumerate()
                .map(|(i, name)| json!({"column": name, "channel": i.to_string()}))
                .collect::<Vec<_>>(),
        },
        "conditioning": {"remove_mean": false, "highpass_hz": null, "fix_ends": false,
                         "lead_in_s": 0.0, "lead_out_s": 0.0},
        "identification": {"level_rule": c.level_rule},
        "prediction": {"judge_reachable": c.judge_reachable},
        "ladder": {"rungs_db": c.rungs_db, "max_plays_per_rung": c.max_plays,
                   "rung_rule": c.rung_rule},
        "law": {"id": c.law_id, "params": c.law_params},
        "band_hz": [c.band_hz.0, c.band_hz.1],
    });
    if c.guard == Guard::Widened {
        let lim = hertzforge_mimo_twr::limits::MAX_RISE_DB;
        cfg["tolerances"] = json!({
            "envelope_abort_frac": hertzforge_mimo_twr::limits::MAX_ENVELOPE_ABORT_FRAC,
            "envelope_points_out": hertzforge_mimo_twr::limits::MAX_ENVELOPE_POINTS_OUT,
        });
        let id_max = sds_control::mimo_twr::config::defaults()["identification"]["max_drive_vrms"]
            .as_f64()
            .expect("the protocol's default");
        cfg["identification"]["max_drive_vrms"] = json!(id_max / WIDENED_HEADROOM);
        cfg["limits"] = json!({
            "max_peak_rise_db": lim, "max_line_rise_db": lim,
            "first_drive_ratio": hertzforge_mimo_twr::limits::MAX_FIRST_DRIVE_RATIO,
            "divergence_plays": WIDENED_DIVERGENCE_PLAYS,
            "unseen_share_alarm_pct": null, "unseen_share_stop_pct": null,
            "unseen_peak_alarm_pct": null, "unseen_peak_stop_pct": null,
        });
    }
    cfg
}

/// How a run ended, for its outcome.
struct Ended {
    class: &'static str,
    end: Option<RunEnd>,
    message: Option<String>,
}

/// The outcome's class of an engine's end (FORMAT_RUN.md, `outcome.class`).
fn class_of(end: &RunEnd, reports: &[PlayReport], top_db: f64, max_plays: u64) -> &'static str {
    let kind = end.trip.as_ref().map(|t| t.kind);
    if kind == Some(TripKind::Divergence) {
        return "diverged";
    }
    match end.outcome {
        Outcome::Completed => "completed",
        Outcome::NotConverged => {
            let full = reports
                .iter()
                .filter(|p| (p.rung_db - top_db).abs() < 1e-9)
                .count() as u64;
            let last_full = reports
                .last()
                .is_some_and(|p| (p.rung_db - top_db).abs() < 1e-9);
            if last_full && full >= max_plays && kind == Some(TripKind::NotConverged) {
                "not_passed"
            } else {
                "rung_not_left"
            }
        }
        Outcome::LawFault => "law_fault",
        Outcome::Fault => "station_fault",
        _ if kind == Some(TripKind::Station) => "station_fault",
        _ if kind == Some(TripKind::LawFault) => "law_fault",
        _ => "tripped",
    }
}

fn outcome_name(o: Outcome) -> &'static str {
    match o {
        Outcome::Completed => "completed",
        Outcome::OperatorStop => "operator_stop",
        Outcome::OperatorAbort => "operator_abort",
        Outcome::SafeStop => "safe_stop",
        Outcome::Aborted => "aborted",
        Outcome::NotConverged => "not_converged",
        Outcome::LawFault => "law_fault",
        Outcome::Fault => "fault",
    }
}

/// One play's line in the run file, with its record where the play left one.
struct PlayLine {
    json: Value,
    worst: f64,
    worst_full: f64,
    exposure_worst: f64,
    law_call_s: Option<f64>,
}

#[allow(clippy::too_many_arguments)]
fn play_line(
    r: &Resolved,
    rep: &PlayReport,
    rec: Option<&PlayRecord>,
    held: Option<&Result<Vec<f64>, String>>,
) -> PlayLine {
    let n = r.case.record_len;
    let fac = 10f64.powf(rep.rung_db / 20.0);
    let judged = r.judge.as_ref().unwrap_or(&r.reference);
    let mut out = json!({
        "index": rep.play_index,
        "kind": rep.kind.as_str(),
        "rung_db": n9(rep.rung_db),
        "full_level": rep.rung_db.abs() < 1e-9,
        "passed": rep.verdict.passed,
        "engine_rms_error_pct": n9s(rep.verdict.controls.iter().map(|c| c.rms_error_pct)),
        "limited": rep.limited,
        "trip": rep.trip.as_ref().map(|t| json!({
            "kind": t.kind.as_str(), "channel": t.channel.as_ref().map(|c| channel_name(r, c)),
            "value": n9(t.value), "bound": n9(t.bound)})),
    });
    let (mut worst, mut worst_full, mut exposure_worst) = (f64::NAN, f64::NAN, f64::NAN);
    match rec.filter(|rec| rec.controls.len() == r.controls.len() * n) {
        Some(rec) => {
            let (per, glob) = errors_pct(&judged.samples, &rec.controls, n, fac);
            let wi = per
                .iter()
                .enumerate()
                .fold(0, |b, (i, v)| if *v > per[b] || v.is_nan() { i } else { b });
            worst = per[wi];
            out["rms_error_pct"] = n9s(per.iter().copied());
            out["worst_control"] = json!(r.controls[wi]);
            out["worst_rms_error_pct"] = n9(worst);
            out["global_rms_error_pct"] = n9(glob);
            if r.judge.is_some() {
                let (full, _) = errors_pct(&r.reference.samples, &rec.controls, n, fac);
                worst_full = max_of(&full);
                out["rms_error_full_pct"] = n9s(full);
                out["worst_rms_error_full_pct"] = n9(worst_full);
            } else {
                worst_full = worst;
                out["rms_error_full_pct"] = Value::Null;
                out["worst_rms_error_full_pct"] = Value::Null;
            }
            let nd = rec.drive_ids.len();
            // In the case's volts: the engine's times the guard's headroom.
            let k = r.case.guard.headroom();
            let drives: Vec<&[f64]> = (0..nd).map(|d| &rec.drives[d * n..(d + 1) * n]).collect();
            out["drive_rms_v"] = n9s(drives.iter().map(|d| k * rms(d)));
            out["drive_peak_v"] = n9s(drives
                .iter()
                .map(|d| k * d.iter().fold(0.0f64, |m, v| m.max(v.abs()))));
            let (sc, pc) = exposures(&r.reference.samples, &rec.controls, n, r.case.section);
            let mut ex = json!({
                "short_time_db_controls": n9s(sc.iter().copied()),
                "peak_db_controls": n9s(pc.iter().copied()),
                "overtest_controls": sc.iter().filter(|v| **v > OVERTEST_DB).count(),
                "short_time_db_held_out": null, "peak_db_held_out": null,
                "overtest_held_out": null, "held_out_note": null,
            });
            let mut all: Vec<f64> = sc.iter().chain(&pc).copied().collect();
            match (held, &r.held_out_reference) {
                (Some(Ok(h)), Some(hr)) => {
                    let (sh, ph) = exposures(&hr.samples, h, n, r.case.section);
                    ex["short_time_db_held_out"] = n9s(sh.iter().copied());
                    ex["peak_db_held_out"] = n9s(ph.iter().copied());
                    ex["overtest_held_out"] =
                        json!(sh.iter().filter(|v| **v > OVERTEST_DB).count());
                    all.extend(sh.iter().chain(&ph));
                }
                (Some(Err(why)), _) => ex["held_out_note"] = json!(why),
                _ => {}
            }
            exposure_worst = max_of(&all);
            ex["worst_db"] = n9(exposure_worst);
            out["exposure"] = ex;
        }
        None => {
            for k in [
                "rms_error_pct",
                "worst_control",
                "worst_rms_error_pct",
                "global_rms_error_pct",
                "rms_error_full_pct",
                "worst_rms_error_full_pct",
                "drive_rms_v",
                "drive_peak_v",
                "exposure",
            ] {
                out[k] = Value::Null;
            }
        }
    }
    PlayLine {
        json: out,
        worst,
        worst_full,
        exposure_worst,
        law_call_s: rep.law_call.as_ref().map(|c| c.took_s),
    }
}

/// The name of the run's channel `id` (a table row's index as text): the control, gauge or
/// drive it is.
fn channel_name(r: &Resolved, id: &str) -> String {
    let (nc, nh) = (r.controls.len(), r.held_out.len());
    match id.parse::<usize>() {
        Ok(i) if i < nc => r.controls[i].clone(),
        Ok(i) if i < nc + nh => r.held_out[i - nc].clone(),
        Ok(i) if i - nc - nh < r.st.drive_names.len() => r.st.drive_names[i - nc - nh].clone(),
        _ => id.to_owned(),
    }
}

/// The run folder: claimed before anything runs. A folder that exists must be empty; one
/// that does not is made with a call that fails when it exists. Every file is then created
/// with a call that fails when it exists, so nothing is ever written over.
fn claim(out: &Path) -> Result<(), Refused> {
    match std::fs::read_dir(out) {
        Ok(mut it) => {
            if it.next().is_some() {
                return Err(no(format!(
                    "the run folder {} is not empty: a run folder is never overwritten",
                    out.display()
                )));
            }
            Ok(())
        }
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => std::fs::create_dir(out)
            .map_err(|e| no(format!("the run folder {}: {e}", out.display()))),
        Err(e) => Err(no(format!("the run folder {}: {e}", out.display()))),
    }
}

fn write_new(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let mut f = std::fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .open(path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    f.write_all(bytes)
        .map_err(|e| format!("{}: {e}", path.display()))
}

fn f8_bytes(x: &[f64]) -> Vec<u8> {
    x.iter().flat_map(|v| v.to_le_bytes()).collect()
}

// ---------------------------------------------------------------------------------------
// What the law is given (`--write-model`, `--ideal-frf`).
// ---------------------------------------------------------------------------------------

/// The file holding the model the law was given (FORMAT_RUN.md, `law_identification.f8`).
const LAW_ID_FILE: &str = "law_identification.f8";

/// The columns of [`LAW_ID_FILE`], in order, one row a grid line.
const LAW_ID_COLUMNS: [&str; 9] = [
    "frequency_hz",
    "response_re",
    "response_im",
    "limit_response_re",
    "limit_response_im",
    "coherence",
    "limit_coherence",
    "trusted",
    "condition",
];

/// What the law's factory saw: the model of its first build, how many builds there were,
/// and the law's first seed answer (full level, the engine's volts,
/// as the law gave it, before the engine's checks).
#[derive(Default)]
struct Given {
    model: Option<Model>,
    builds: u32,
    seed: Option<Vec<f64>>,
}

/// The law's factory, wrapped: it keeps what [`Given`] holds and, with `--ideal-frf`,
/// gives the law `ideal` (controls by drives per line, the engine's volts and convention)
/// in place of the identification's response, every line trusted and of coherence 1. The
/// engine's own model (the prediction, the trusted sets, the first-drive check, the hold)
/// is not touched: only the law's copy of the setup is.
struct LawTap {
    inner: Arc<dyn MimoTwrLawFactory>,
    ideal: Arc<Mutex<Option<MatrixStack>>>,
    given: Arc<Mutex<Given>>,
}

impl MimoTwrLawFactory for LawTap {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        let mut s = setup.clone();
        if let Some(r) = self.ideal.lock().expect("ideal").clone() {
            assert_eq!(
                r.dims(),
                s.model.response.dims(),
                "the ideal response's size"
            );
            s.model.response = r;
            s.model.coherence.iter_mut().for_each(|c| *c = 1.0);
            s.model.trusted.iter_mut().for_each(|t| *t = true);
        }
        {
            let mut g = self.given.lock().expect("given");
            if g.model.is_none() {
                g.model = Some(s.model.clone());
            }
            g.builds += 1;
        }
        let law = self.inner.build(&s)?;
        Ok(Box::new(SeedTap {
            inner: law,
            given: self.given.clone(),
        }))
    }
    fn describe(&self) -> LawDescriptor {
        self.inner.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.inner.manifest()
    }
    fn kind(&self) -> LawKind {
        self.inner.kind()
    }
    fn call_deadline_s(&self) -> Option<f64> {
        self.inner.call_deadline_s()
    }
}

/// The law, wrapped to keep its first seed answer.
struct SeedTap {
    inner: Box<dyn MimoTwrLaw + Send>,
    given: Arc<Mutex<Given>>,
}

impl MimoTwrLaw for SeedTap {
    fn name(&self) -> &str {
        self.inner.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        let r = self.inner.seed(inputs, out);
        if r.is_ok() && inputs.segment_index == 0 {
            let mut g = self.given.lock().expect("given");
            if g.seed.is_none() {
                g.seed = Some(out.drive.clone());
            }
        }
        r
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.inner.iterate(inputs, out)
    }
}

/// The simulator station's own delay, frames: from the drive frame the engine writes to
/// the response frame it reads, on a structure with no delay of its own. It is 0. The
/// station's facts state a lookahead (`cover_frames`, [`COVER_FRAMES`]) and the engine
/// derives its first lag from it (`derived_lag_frames`), but the simulator states that
/// lookahead in its caps only: its output queue and its plant do not change with it. Its
/// input and output advance on one sample index, and it answers every frame of a block
/// (`block_frames`) at that frame's index, so the block adds nothing either. The test
/// `a_unit_impulse_through_the_station_comes_back_after_the_pipeline` shows it.
const PIPELINE_FRAMES: usize = 0;

/// The structure's small-signal response at the control rows on the identification's
/// grid (`lines` lines `df_hz` apart), in the engine's convention: per engine volt (the
/// station's gain `gain` in front of the structure) and turned by `exp(+j w turn / fs)`,
/// the lag the engine took out less the station's own delay.
fn ideal_response(
    plant: &PlantModel,
    nc: usize,
    lines: usize,
    df_hz: f64,
    fs_hz: f64,
    gain: f64,
    turn: f64,
) -> MatrixStack {
    let h = plant.analytic_frf(lines, df_hz, fs_hz);
    let nd = h.cols();
    let mut out = MatrixStack::zeros(lines, nc, nd);
    for k in 0..lines {
        let ph = std::f64::consts::TAU * k as f64 * df_hz * turn / fs_hz;
        let rot = C64::new(ph.cos(), ph.sin()) * gain;
        for i in 0..nc {
            for j in 0..nd {
                out.set(k, i, j, h.get(k, i, j) * rot);
            }
        }
    }
    out
}

/// The measured response `meas` against the ideal `ideal` (controls by drives per line,
/// the same units): the size and the angle of the measured over the ideal, element by
/// element, over the elements of trusted controls (`trusted`, control-major) at least
/// 1/1000 of their line's largest; and the delay left between the two, samples, from the
/// straight line that best fits the angle of the summed products against frequency.
fn compare_responses(
    meas: &MatrixStack,
    ideal: &MatrixStack,
    df_hz: f64,
    trusted: &[bool],
    fs_hz: f64,
) -> Value {
    let (lines, nc, nd) = meas.dims();
    let (mut dbs, mut degs) = (Vec::new(), Vec::new());
    let mut fit: Vec<(f64, f64)> = Vec::new();
    for k in 0..lines {
        let (m, v) = (meas.line(k), ideal.line(k));
        let big = m.iter().map(|x| x.norm()).fold(0.0, f64::max);
        let mut sum = C64::new(0.0, 0.0);
        for c in (0..nc).filter(|&c| trusted.get(c * lines + k).copied().unwrap_or(false)) {
            for d in 0..nd {
                let (a, b) = (m[c * nd + d], v[c * nd + d]);
                if a.norm() >= 1e-3 * big && a.norm() > 0.0 && b.norm() > 0.0 {
                    dbs.push((20.0 * (a.norm() / b.norm()).log10()).abs());
                    degs.push((a / b).arg().to_degrees().abs());
                    sum += a * b.conj() / (a.norm() * b.norm());
                }
            }
        }
        if sum.norm() > 0.0 {
            fit.push((k as f64 * df_hz, sum.arg()));
        }
    }
    // Unwrap along frequency, then a least-squares line.
    let tau = std::f64::consts::TAU;
    let (mut prev, mut off) = (0.0, 0.0);
    let mut pts = Vec::with_capacity(fit.len());
    for (i, &(f, a)) in fit.iter().enumerate() {
        if i > 0 {
            let d = a + off - prev;
            off -= tau * (d / tau).round();
        }
        prev = a + off;
        pts.push((f, prev));
    }
    let delay = if pts.len() >= 2 {
        let n = pts.len() as f64;
        let mf = pts.iter().map(|p| p.0).sum::<f64>() / n;
        let ma = pts.iter().map(|p| p.1).sum::<f64>() / n;
        let sxy: f64 = pts.iter().map(|p| (p.0 - mf) * (p.1 - ma)).sum();
        let sxx: f64 = pts.iter().map(|p| (p.0 - mf) * (p.0 - mf)).sum();
        let slope = if sxx > 0.0 { sxy / sxx } else { 0.0 };
        slope * fs_hz / tau
    } else {
        f64::NAN
    };
    let med = |v: &mut Vec<f64>| -> f64 {
        v.sort_by(f64::total_cmp);
        v.get(v.len() / 2).copied().unwrap_or(f64::NAN)
    };
    json!({
        "elements": dbs.len(),
        "median_db": n9(med(&mut dbs)), "largest_db": n9(dbs.last().copied().unwrap_or(f64::NAN)),
        "median_deg": n9(med(&mut degs)), "largest_deg": n9(degs.last().copied().unwrap_or(f64::NAN)),
        "fitted_delay_samples": n9(delay),
    })
}

/// [`LAW_ID_FILE`]'s bytes for the model `m`, its responses divided by `per_volt` (the
/// guard's headroom: the file is per case volt): little-endian float64, one row a grid line,
/// the columns [`LAW_ID_COLUMNS`].
fn law_id_bytes(m: &Model, per_volt: f64) -> Vec<u8> {
    let (lines, nc, nd) = m.response.dims();
    let nl = m.limit_response.rows();
    let mut row: Vec<f64> = Vec::with_capacity(2 + 2 * (nc + nl) * nd + 2 * nc + nl);
    let mut out = Vec::with_capacity(lines * row.capacity() * 8);
    for k in 0..lines {
        row.clear();
        row.push(k as f64 * m.grid_df_hz);
        let r = m.response.line(k);
        row.extend(r.iter().map(|z| z.re / per_volt));
        row.extend(r.iter().map(|z| z.im / per_volt));
        if nl > 0 {
            let l = m.limit_response.line(k);
            row.extend(l.iter().map(|z| z.re / per_volt));
            row.extend(l.iter().map(|z| z.im / per_volt));
        }
        row.extend((0..nc).map(|c| m.coherence[c * lines + k]));
        row.extend((0..nl).map(|c| m.limit_coherence[c * lines + k]));
        row.extend((0..nc).map(|c| if m.trusted[c * lines + k] { 1.0 } else { 0.0 }));
        row.push(m.condition[k]);
        out.extend(row.iter().flat_map(|v| v.to_le_bytes()));
    }
    out
}

/// The engine's first-drive check (`first_drive_ratios` in the engine), restated from the
/// law math's public pieces: the response the model `response` (lines `df_hz` apart, read
/// between lines by `ModelGrid::response_at`, every line trusted) predicts for `drive`
/// (drives x n), each control's peak about its mean over its reference's; 0 where the
/// reference is flat.
fn first_drive_ratios(
    df_hz: f64,
    response: &MatrixStack,
    fs_hz: f64,
    drive: &[f64],
    reference: &[f64],
) -> Vec<f64> {
    use hertzforge_mimo_twr::law_math::{model::ModelGrid, spectrum, Model as GridModel};
    let (gl, nc, nd) = response.dims();
    let n = drive.len() / nd.max(1);
    let lines = n / 2 + 1;
    let grid = ModelGrid::new(&GridModel {
        df_hz,
        lines: gl,
        controls: nc,
        drives: nd,
        response: response.data().to_vec(),
        trusted: vec![true; nc * gl],
    });
    let y = match (grid, spectrum::channels_rfft(drive, nd, n)) {
        (Ok(grid), Ok(ds)) => {
            let mut ys = vec![C64::new(0.0, 0.0); nc * lines];
            let mut h = vec![C64::new(0.0, 0.0); nc * nd];
            let df = fs_hz / n as f64;
            for k in 0..lines {
                grid.response_at(k as f64 * df, &mut h);
                for c in 0..nc {
                    ys[c * lines + k] = (0..nd).map(|d| h[c * nd + d] * ds[d * lines + k]).sum();
                }
            }
            spectrum::channels_irfft(&ys, nc, n).unwrap_or_else(|_| vec![0.0; nc * n])
        }
        _ => vec![0.0; nc * n],
    };
    let peak = |x: &[f64]| {
        let m = mean(x);
        x.iter().fold(0.0f64, |a, v| a.max((v - m).abs()))
    };
    (0..nc)
        .map(|c| {
            let pr = peak(&reference[c * n..(c + 1) * n]);
            if pr > 0.0 {
                peak(&y[c * n..(c + 1) * n]) / pr
            } else {
                0.0
            }
        })
        .collect()
}

/// What `run` reports to its caller: the exit status and the run folder's files.
struct Done {
    exit: i32,
    /// The engine's identification (its own model, the engine's volts), for the tests.
    #[cfg_attr(not(test), allow(dead_code))]
    model: Option<Model>,
}

/// The run's options (FORMAT_RUN.md, `options`).
#[derive(Debug, Clone, Copy, Default)]
struct Opts {
    /// `--record`: the last play's arrays.
    record: bool,
    /// `--write-model`: the model the law was given ([`LAW_ID_FILE`]).
    write_model: bool,
    /// `--ideal-frf`: the law is given the structure's small-signal response.
    ideal_frf: bool,
}

/// The end of a run the engine holds for coherence after its identification, and the
/// outcome's `coherence_hold`: the controls under the engine's trusted-share floor and
/// their shares. `err` is the identification's error where the engine set the hold and
/// then refused the prediction.
fn coherence_end(
    e: &MimoTwrEngine,
    r: &Resolved,
    err: Option<&hertzforge_mimo_twr::EngineError>,
) -> (Ended, Value) {
    let floor_pct = 100.0 * MIN_TRUSTED_SHARE;
    let under: Vec<(String, f64)> = e
        .record()
        .identification
        .as_ref()
        .map(|i| {
            r.controls
                .iter()
                .zip(&i.trusted_pct)
                .filter(|(_, s)| **s < floor_pct)
                .map(|(name, s)| (name.clone(), *s))
                .collect()
        })
        .unwrap_or_default();
    let mut message = format!(
        "the identification did not reach its coherence: {} under the trusted share of \
         {floor_pct} %; nothing drives until a reset",
        under
            .iter()
            .map(|(name, s)| format!("{name} {s:.1} %"))
            .collect::<Vec<_>>()
            .join(", ")
    );
    if let Some(err) = err {
        message.push_str(&format!("; then {err}"));
    }
    let hold = json!({
        "floor_pct": n9(floor_pct),
        "controls": under.iter().map(|(name, _)| name.clone()).collect::<Vec<_>>(),
        "trusted_pct": n9s(under.iter().map(|(_, s)| *s)),
    });
    (
        Ended {
            class: "coherence_hold",
            end: None,
            message: Some(message),
        },
        hold,
    )
}

/// Run the case `case_path` with the root `root` into `out`. `Err` is a refusal (nothing
/// written); `Ok` carries the exit status of a run whose folder is written.
fn run(case_path: &Path, root: &Path, out: &Path, opts: Opts) -> Result<Done, Refused> {
    let record = opts.record;
    let started = Instant::now();
    // A non-empty run folder is refused before the case is even read.
    if std::fs::read_dir(out).is_ok_and(|mut it| it.next().is_some()) {
        return Err(no(format!(
            "the run folder {} is not empty: a run folder is never overwritten",
            out.display()
        )));
    }
    let case_bytes =
        std::fs::read(case_path).map_err(|e| no(format!("{}: {e}", case_path.display())))?;
    let r = resolve(&case_bytes, root)?;
    let c = &r.case;
    let (nc, nh, nd) = (r.controls.len(), r.held_out.len(), r.st.drive_names.len());
    let n = c.record_len;

    // The reference set the engine plays, and the configuration as the service reads it.
    let ref_sha256 = r.reference.data_sha256.clone();
    let set = ReferenceSet {
        sha256: ref_sha256.clone(),
        fs_hz: c.fs_hz,
        frames: n,
        columns: r
            .controls
            .iter()
            .enumerate()
            .map(|(i, name)| ReferenceColumn {
                name: name.clone(),
                units: UNITS.into(),
                samples: r.reference.samples[i * n..(i + 1) * n].to_vec(),
            })
            .collect(),
    };
    let wire = sds_control::mimo_twr::config::parse(&config_json(&r, &ref_sha256))
        .map_err(|e| no(format!("the engine's configuration: {}", e.message)))?;
    let tbl = table(nc, nh, nd);
    let facts = mtl::facts::builtin_facts(mtl::choice::builtin_decl(&c.law_id).expect("checked"));
    let read_set = sds_control::mimo_twr::reference::ReadSet {
        set: set.clone(),
        sidecar: Value::Null,
        folder: PathBuf::new(),
    };
    let (report, derived) =
        sds_control::mimo_twr::config::check(&wire, &tbl, Ok(&read_set), Ok(&facts));
    if !report.errors.is_empty() || derived.is_none() {
        let why: Vec<String> = report
            .errors
            .iter()
            .map(|i| format!("{}: {}", i.reason, i.message))
            .collect();
        return Err(no(format!(
            "the control service's check refused the setup: {}",
            why.join("; ")
        )));
    }
    let params = sds_control::mimo::adapter::params_of(&facts.params, &c.law_params);
    let inner =
        mtl::resolve_builtin_with(&c.law_id, &params).map_err(|e| no(format!("run.law: {e}")))?;
    let ideal_slot: Arc<Mutex<Option<MatrixStack>>> = Arc::new(Mutex::new(None));
    let given: Arc<Mutex<Given>> = Arc::new(Mutex::new(Given::default()));
    let factory: Arc<dyn MimoTwrLawFactory> = Arc::new(LawTap {
        inner,
        ideal: ideal_slot.clone(),
        given: given.clone(),
    });
    let descriptor = factory.describe();
    let mut e = MimoTwrEngine::new(
        wire.config.clone(),
        Arc::new(set),
        factory,
        sds_control::mimo_twr::run::whole_call,
    )
    .map_err(|e| no(format!("the engine refused the setup: {e}")))?;

    // Nothing has run yet: the folder is claimed now.
    claim(out)?;

    let tap = Arc::new(Mutex::new(Tap::default()));
    let station = station_of(&r, tap.clone());

    let mut ended: Option<Ended> = None;
    let mut lines: Vec<PlayLine> = Vec::new();
    let mut last_arrays: Option<(PlayRecord, Option<Vec<f64>>)> = None;
    let t_identify = Instant::now();
    let mut identify_s = 0.0;
    let mut coherence_hold: Option<Value> = None;
    if let Err(err) = e.arm(Box::new(station), tbl, StationClass::HertzforgeSim) {
        ended = Some(Ended {
            class: "refused_by_engine",
            end: None,
            message: Some(format!("the run could not arm: {err}")),
        });
    }
    if ended.is_none() {
        match e.identify().cloned() {
            // The identification did not reach its coherence: the engine holds the run
            // and drives nothing more until a reset, so no play is tried. The engine may
            // set the hold and then refuse the prediction it forms; the run is held either
            // way, so both end here.
            Err(err) if e.state() == (RunState::Held, Phase::CoherenceHold) => {
                let (end, hold) = coherence_end(&e, &r, Some(&err));
                ended = Some(end);
                coherence_hold = Some(hold);
            }
            Err(err) => {
                ended = Some(Ended {
                    class: if e.state().0 == RunState::Finished {
                        "station_fault"
                    } else {
                        "refused_by_engine"
                    },
                    end: e.end().cloned(),
                    message: Some(format!("the identification ended the run: {err}")),
                })
            }
            Ok(_) if e.state() == (RunState::Held, Phase::CoherenceHold) => {
                let (end, hold) = coherence_end(&e, &r, None);
                ended = Some(end);
                coherence_hold = Some(hold);
            }
            Ok(p)
                if p.held && e.state().1 == Phase::PredictionHold && c.guard == Guard::Widened =>
            {
                // The testbed has no prediction hold. The engine's two answers are to judge
                // a held control against its reachable reference or to widen its gate; the
                // first changes the judgment least, so the widened guard answers each held
                // control so, as an operator would, and the run file says which.
                let answers: Vec<HoldAnswer> = p
                    .controls
                    .iter()
                    .filter(|c| c.held)
                    .map(|c| HoldAnswer {
                        channel: c.channel.clone(),
                        choice: HoldChoice::JudgeReachable,
                    })
                    .collect();
                if let Err(err) = e.resolve_hold(&answers) {
                    ended = Some(Ended {
                        class: "held",
                        end: None,
                        message: Some(format!(
                            "the prediction's hold could not be answered: {err}"
                        )),
                    });
                }
            }
            Ok(p) => {
                if p.held && e.state().1 == Phase::PredictionHold {
                    ended = Some(Ended {
                        class: "held",
                        end: None,
                        message: Some(
                            p.controls
                                .iter()
                                .filter(|c| c.held)
                                .map(|c| {
                                    format!(
                                        "{}: {}",
                                        channel_name(&r, &c.channel),
                                        c.note.clone().unwrap_or_default()
                                    )
                                })
                                .collect::<Vec<_>>()
                                .join("; "),
                        ),
                    });
                }
            }
        }
        identify_s = t_identify.elapsed().as_secs_f64();
    }
    // The structure's small-signal response in the engine's convention, on the
    // identification's grid: what `--ideal-frf` gives the law (the law is built at the
    // first play), and what the measured model is compared with.
    let ideal = {
        let rr = e.record();
        match (rr.identification.as_ref(), rr.station.as_ref()) {
            (Some(i), Some(_)) => {
                let turn = rr.lag_frames as f64 - PIPELINE_FRAMES as f64;
                Some(ideal_response(
                    &r.plant,
                    nc,
                    i.model.lines(),
                    i.model.grid_df_hz,
                    c.fs_hz,
                    c.drive_gain * c.guard.headroom(),
                    turn,
                ))
            }
            _ => None,
        }
    };
    if opts.ideal_frf {
        *ideal_slot.lock().expect("ideal") = ideal.clone();
    }
    tap.lock().expect("tap").samples.clear();
    let t_plays = Instant::now();
    let mut reports_seen = 0usize;
    while ended.is_none() {
        let (state, phase) = e.state();
        if state == RunState::Finished {
            break;
        }
        let step = match phase {
            Phase::Holding => e.advance(),
            _ => e.play().map(|_| ()),
        };
        let recs = e.take_play_records();
        let (copy, channels) = {
            let mut t = tap.lock().expect("tap");
            (std::mem::take(&mut t.samples), t.channels)
        };
        let reports = e.reports().to_vec();
        for rep in &reports[reports_seen..] {
            let rec = recs.iter().find(|x| x.play_index == rep.play_index);
            let held = match (rec, nh) {
                (Some(rec), nh) if nh > 0 => Some(held_out_of(&copy, channels, rec, nh)),
                _ => None,
            };
            lines.push(play_line(&r, rep, rec, held.as_ref()));
            if record {
                if let Some(rec) = rec {
                    last_arrays = Some((rec.clone(), held.and_then(Result::ok)));
                }
            }
        }
        reports_seen = reports.len();
        if let Err(err) = step {
            if e.state().0 != RunState::Finished {
                ended = Some(Ended {
                    class: "station_fault",
                    end: e.end().cloned(),
                    message: Some(format!("the run could not go on: {err}")),
                });
            }
        }
    }
    let plays_s = t_plays.elapsed().as_secs_f64();
    let reports = e.reports().to_vec();
    let top_db = *c.rungs_db.last().expect("checked");
    let ended = ended.unwrap_or_else(|| {
        let end = e.end().cloned().expect("finished implies an end");
        Ended {
            class: class_of(&end, &reports, top_db, c.max_plays),
            end: Some(end),
            message: None,
        }
    });

    // The outcome.
    let rungs: Vec<f64> = reports.iter().fold(Vec::new(), |mut v, p| {
        if !v.iter().any(|x: &f64| (x - p.rung_db).abs() < 1e-9) {
            v.push(p.rung_db);
        }
        v
    });
    let rungs_passed = rungs
        .iter()
        .filter(|g| {
            reports
                .iter()
                .any(|p| (p.rung_db - **g).abs() < 1e-9 && p.verdict.passed)
        })
        .count();
    let top = rungs.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let at_top: Vec<&PlayLine> = lines
        .iter()
        .filter(|l| {
            l.json["rung_db"]
                .as_f64()
                .is_some_and(|x| (x - top).abs() < 1e-9)
        })
        .collect();
    let last_top = at_top.iter().rev().find(|l| l.worst.is_finite());
    let gate = wire.config.tolerances.gate_pct;
    let full_lines: Vec<&PlayLine> = lines
        .iter()
        .filter(|l| l.json["full_level"].as_bool() == Some(true) && l.worst.is_finite())
        .collect();
    let ends_in_gate = full_lines.last().is_some_and(|l| {
        l.json["rms_error_pct"]
            .as_array()
            .is_some_and(|a| a.iter().all(|v| v.as_f64().is_some_and(|x| x <= gate)))
    });
    let trip = ended.end.as_ref().and_then(|x| x.trip.clone());
    let guard = match ended.class {
        "tripped" | "station_fault" => trip.as_ref().map(|t| t.kind.as_str()),
        _ => None,
    };
    let reached_end = matches!(ended.class, "completed" | "not_passed");
    let best_top = at_top
        .iter()
        .map(|l| l.worst)
        .filter(|v| v.is_finite())
        .reduce(f64::min)
        .map_or(Value::Null, n9);
    let exposure_worst = {
        let all: Vec<f64> = lines
            .iter()
            .map(|l| l.exposure_worst)
            .filter(|v| !v.is_nan())
            .collect();
        if all.is_empty() {
            Value::Null
        } else {
            n9(max_of(&all))
        }
    };
    let outcome = json!({
        "class": ended.class,
        "reached_end": reached_end,
        "engine_outcome": ended.end.as_ref().map(|x| outcome_name(x.outcome)),
        "reason": ended.end.as_ref().map(|x| x.reason.clone()),
        "detail": ended.end.as_ref().map(|x| x.detail.clone()).or(ended.message.clone()),
        "guard": guard,
        "channel": trip.as_ref().and_then(|t| t.channel.as_ref()).map(|ch| channel_name(&r, ch)),
        "rungs_reached": rungs.len(),
        "rungs_passed": rungs_passed,
        "top_rung_db": if rungs.is_empty() { Value::Null } else { n9(top) },
        "plays": reports.len(),
        "full_level_plays": reports.iter().filter(|p| p.rung_db.abs() < 1e-9).count(),
        "final_worst_rms_error_pct": last_top.map(|l| n9(l.worst)),
        "final_worst_rms_error_full_pct": last_top.map(|l| n9(l.worst_full)),
        "best_worst_rms_error_pct": best_top,
        "ends_in_gate": ends_in_gate,
        "exposure_worst_db": exposure_worst,
        "coherence_hold": coherence_hold,
    });

    // The record's identification and prediction, as the engine took them.
    let rr = e.record();
    let k = c.guard.headroom();
    let given = std::mem::take(&mut *given.lock().expect("given"));
    // The model the law was given is the engine's own unless the law was given the ideal.
    if let (Some(g), Some(i), false) = (&given.model, &rr.identification, opts.ideal_frf) {
        if *g != i.model {
            return Err(no(
                "the model the law was given is not the engine's identification",
            ));
        }
    }
    let law_file = match (&given.model, opts.write_model) {
        (Some(m), true) => Some(law_id_bytes(m, k)),
        _ => None,
    };
    // The first drive's predicted response over its reference, per control, as the
    // engine's check reads it: the law's seed with its ends brought to rest, on the
    // engine's measured model.
    let first_ratio = match (&given.seed, &rr.identification) {
        (Some(seed), Some(i)) => RestTaper::new(n, rr.section_start, rr.section_len).map(|t| {
            let mut d = seed.clone();
            t.apply(&mut d);
            first_drive_ratios(
                i.model.grid_df_hz,
                &i.model.response,
                c.fs_hz,
                &d,
                &r.reference.samples,
            )
        }),
        _ => None,
    };
    let first_refused = reports.is_empty()
        && ended.end.as_ref().is_some_and(|x| {
            x.outcome == Outcome::LawFault && x.detail.contains(&OutputRule::FirstDrive.to_string())
        });
    if let (Some(fr), Some(l)) = (&first_ratio, lines.first_mut()) {
        if l.json["kind"] == "seed" {
            l.json["first_drive_ratio"] = n9s(fr.iter().copied());
        }
    }
    let mut outcome = outcome;
    outcome["first_drive_ratio"] = match (&first_ratio, first_refused) {
        (Some(fr), true) => n9s(fr.iter().copied()),
        _ => Value::Null,
    };
    let identification = rr.identification.as_ref().map(|i| {
        let pipeline = rr.station.as_ref().map(|_| PIPELINE_FRAMES);
        let turn = pipeline.map(|p| rr.lag_frames as i64 - p as i64);
        let law_given = match (&law_file, &given.model) {
            (Some(b), Some(m)) => json!({
                "file": LAW_ID_FILE, "sha256": sha256_hex(b), "lines": m.lines(),
                "controls": m.response.rows(), "limits": m.limit_response.rows(),
                "drives": m.response.cols(), "builds": given.builds,
                "columns": LAW_ID_COLUMNS,
                "units": format!("{UNITS} per V (the case's volts)"),
            }),
            _ => Value::Null,
        };
        let ideal_vs_measured = ideal.as_ref().map_or(Value::Null, |h| {
            let mut v = compare_responses(
                &i.model.response,
                h,
                i.model.grid_df_hz,
                &i.model.trusted,
                c.fs_hz,
            );
            v["delay_turn_samples"] = json!(turn);
            v
        });
        json!({
            "source": if opts.ideal_frf { "ideal_frf" } else { "engine" },
            "law_given": law_given,
            "level_rule": i.level_rule.as_str(), "level_db": n9(i.level_db),
            "drive_vrms": n9s(i.drive_vrms.iter().map(|v| v * k)),
            "control_level_db": n9s(i.control_level_db.iter().copied()),
            "probe_drive_vrms": n9(i.probe_drive_vrms * k),
            "probe_control_level_db": n9s(i.probe_control_level_db.iter().copied()),
            "steps": i.steps.iter().map(|s| json!({
                "drive_vrms": n9s(s.drive_vrms.iter().map(|v| v * k)),
                "control_level_db": n9s(s.control_level_db.iter().copied()),
            })).collect::<Vec<_>>(),
            "grid_points": i.grid_points,
            "grid_df_hz": n9(i.grid_df_hz), "blocks": i.blocks,
            "overlap": n9(i.overlap), "coherence_floor": n9(i.coherence_floor),
            "trusted_pct": n9s(i.trusted_pct.iter().copied()), "frames": i.frames,
            "seconds": n9(i.seconds),
            "lag_frames": rr.lag_frames, "lag_source": rr.lag_source,
            "quiet_frames": rr.quiet_frames,
            "pipeline_frames": pipeline, "delay_turn_samples": turn,
            "ideal_vs_measured": ideal_vs_measured,
        })
    });
    let prediction = rr.prediction.as_ref().map(|p| {
        // The per-line condition list is bulky; the run keeps its summary.
        let mut cond: Vec<f64> = p
            .condition
            .iter()
            .copied()
            .filter(|x| x.is_finite())
            .collect();
        cond.sort_by(f64::total_cmp);
        json!({
            "unreachable_pct": n9s(p.controls.iter().map(|c| c.unreachable_pct)),
            "not_judged_pct": n9s(p.controls.iter().map(|c| c.not_judged_pct)),
            "out_of_reach_pct": n9s(p.controls.iter().map(|c| c.out_of_reach_pct())),
            // The prediction's reading, answered or not: the controls it held.
            "held": p.held || !rr.hold_answers.is_empty(),
            "held_controls": p.controls.iter()
                .filter(|c| c.held || rr.hold_answers.iter().any(|a| a.channel == c.channel))
                .map(|c| channel_name(&r, &c.channel)).collect::<Vec<_>>(),
            "hold_answered": !rr.hold_answers.is_empty(),
            "judged_reachable_controls": p.controls.iter()
                .filter(|c| c.choice == Some(HoldChoice::JudgeReachable))
                .map(|c| channel_name(&r, &c.channel)).collect::<Vec<_>>(),
            "condition_max": n9(cond.last().copied().unwrap_or(f64::NAN)),
            "condition_median": n9(cond.get(cond.len() / 2).copied().unwrap_or(f64::NAN)),
            "condition_lines": cond.len(),
        })
    });
    let runner_sha256 = std::env::current_exe()
        .ok()
        .and_then(|p| std::fs::read(p).ok())
        .map(|b| sha256_hex(&b));
    let refs_rms: Vec<f64> = r.reference.samples.chunks(n).map(rms_about_mean).collect();
    let run_json = json!({
        "schema": "mtwr-run/1",
        "source": "SIM",
        "producer": {"program": "mtwr_run", "engine": "hertzforge-mimo-twr",
                     "simulator": "hertzforge-hal-sim"},
        "case_id": c.case_id,
        "case_sha256": r.case_sha256,
        "case": r.case_echo,
        "runner_sha256": runner_sha256,
        "code_commit": COMMIT,
        "options": {"record": record, "write_model": opts.write_model,
                    "ideal_frf": opts.ideal_frf},
        "structure": {
            "file": c.structure.file, "sha256": r.structure_sha256,
            "structure_id": r.st.raw.get("structure_id"), "variant": r.st.raw.get("variant"),
            "seed": r.st.raw.get("seed"), "kind": r.st.kind,
            "controls": r.controls, "held_out": r.held_out, "drives": r.st.drive_names,
            "n_modes": r.st.n_modes,
        },
        "grid": {"fs_hz": n9(c.fs_hz), "record_len": n, "section": [c.section.0, c.section.1]},
        "reference": {
            "file": c.reference.file, "sha256": r.reference.data_sha256,
            "judge_file": c.judge.as_ref().map(|j| j.file.clone()),
            "judge_sha256": r.judge.as_ref().map(|j| j.data_sha256.clone()),
            "held_out_file": c.held_out_reference.as_ref().map(|j| j.file.clone()),
            "held_out_sha256": r.held_out_reference.as_ref().map(|j| j.data_sha256.clone()),
            "rms": n9s(refs_rms),
            "judged_against": if r.judge.is_some() { "judge_reference" } else { "reference" },
        },
        "law": {"id": c.law_id, "params": c.law_params, "name": descriptor.name,
                "version": descriptor.version},
        "settings": {
            "guard": c.guard.name(), "gate_pct": n9(gate), "ladder_db": n9s(c.rungs_db.iter().copied()),
            "max_plays_per_rung": c.max_plays, "rung_rule": c.rung_rule,
            "level_rule": c.level_rule, "judge_reachable": c.judge_reachable,
            "drive_gain": n9(c.drive_gain), "band_hz": [n9(c.band_hz.0), n9(c.band_hz.1)],
            "noise_rms": n9(c.noise_rms), "noise_seed": c.noise_seed,
            "exposure": {"window": EXPOSURE_WINDOW, "hop": EXPOSURE_HOP,
                         "floor": EXPOSURE_FLOOR, "overtest_db": OVERTEST_DB},
            "engine_config": serde_json::to_value(&wire.config).unwrap_or(Value::Null),
        },
        "identification": identification,
        "prediction": prediction,
        "outcome": outcome,
        "plays": lines.iter().map(|l| l.json.clone()).collect::<Vec<_>>(),
    });
    let write = |name: &str, bytes: &[u8]| -> Result<(), Refused> {
        write_new(&out.join(name), bytes).map_err(no)
    };
    if let Some(b) = &law_file {
        write(LAW_ID_FILE, b)?;
    }
    write(
        "run.json",
        &serde_json::to_vec(&run_json).expect("a JSON value"),
    )?;
    if record {
        std::fs::create_dir(out.join("record"))
            .map_err(|e| no(format!("the record folder: {e}")))?;
        if let Some((rec, held)) = &last_arrays {
            write("record/controls.f8", &f8_bytes(&rec.controls))?;
            let k = c.guard.headroom();
            let case_volts: Vec<f64> = rec.drives.iter().map(|v| v * k).collect();
            write("record/drives.f8", &f8_bytes(&case_volts))?;
            if let Some(h) = held {
                write("record/held_out.f8", &f8_bytes(h))?;
            }
            let meta = json!({
                "play": {"index": rec.play_index, "rung_db": n9(rec.rung_db)},
                "frames": rec.record_len,
                "files": {
                    "controls.f8": r.controls,
                    "held_out.f8": if held.is_some() { json!(r.held_out) } else { Value::Null },
                    "drives.f8": r.st.drive_names,
                },
                "layout": "little-endian float64, channels x frames, row-major",
            });
            write(
                "record/record.json",
                &serde_json::to_vec(&meta).expect("a JSON value"),
            )?;
        }
    }
    let timing = json!({
        "total_s": n9(started.elapsed().as_secs_f64()),
        "identify_s": n9(identify_s),
        "plays_s": n9(plays_s),
        "law_call_s": lines.iter().map(|l| l.law_call_s.map(n9).unwrap_or(Value::Null)).collect::<Vec<_>>(),
        "law_budget_s": reports.iter().map(|p| p.law_call.as_ref().map(|c| n9(c.budget_s)).unwrap_or(Value::Null)).collect::<Vec<_>>(),
    });
    write(
        "timing.json",
        &serde_json::to_vec(&timing).expect("a JSON value"),
    )?;
    Ok(Done {
        exit: if reached_end { 0 } else { 1 },
        model: rr.identification.map(|i| i.model),
    })
}

fn main() {
    let mut it = std::env::args().skip(1);
    let refuse = |m: &str| -> ! {
        eprintln!("mtwr_run: {m}");
        std::process::exit(2)
    };
    let case = it.next().unwrap_or_else(|| refuse(USAGE));
    let (mut root, mut out, mut opts) = (None, None, Opts::default());
    while let Some(a) = it.next() {
        match a.as_str() {
            "--root" => root = it.next(),
            "--out" => out = it.next(),
            "--record" => opts.record = true,
            "--write-model" => opts.write_model = true,
            "--ideal-frf" => opts.ideal_frf = true,
            _ => refuse(&format!("unknown argument {a}\n{USAGE}")),
        }
    }
    let root = PathBuf::from(root.unwrap_or_else(|| refuse(USAGE)));
    let out = PathBuf::from(out.unwrap_or_else(|| refuse(USAGE)));
    match run(Path::new(&case), &root, &out, opts) {
        Ok(d) => std::process::exit(d.exit),
        Err(e) => refuse(&e.0),
    }
}

#[cfg(test)]
mod tests;
