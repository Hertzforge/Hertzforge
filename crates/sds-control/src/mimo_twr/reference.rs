//! The MIMO TWR reference set store (schema/PROTOCOL.md, "MIMO TWR References").
//!
//! A set is made on the analysis side (`hertzforge.io.drive_convert`, its
//! reference mode): a folder holding `reference_set.bin` (eight magic bytes,
//! then the frames as little-endian float64, column after column within each
//! frame) and `reference_set.json` (its rate, frames, columns with their units,
//! and the SHA-256 of the binary file). `mimo_twr.reference.import` reads it by
//! path, checks it as typed values (the file's own SHA-256 against the sidecar,
//! then [`ReferenceSet::validate`]: the rate, the length, the columns, every
//! sample finite, the ends at rest), and keeps one copy under its SHA-256 in
//! the data folder (`mimo_twr/references/<sha256>/`). A run names the set by
//! that SHA-256, and arming reads and checks the stored copy again.
//!
//! All of this is file work: it runs on the service's blocking pool, never on
//! a run thread.

use crate::protocol::{num, ErrorCode, MethodError};
use hertzforge_mimo_twr::{ReferenceColumn, ReferenceSet};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};

/// The sidecar's file name.
pub const SIDECAR: &str = "reference_set.json";
/// The samples' file name.
pub const BINARY: &str = "reference_set.bin";
/// The format the sidecar names, and its version.
pub const FORMAT: &str = "hertzforge-twr-reference";
pub const FORMAT_VERSION: u64 = 1;
/// The eight bytes the samples' file starts with.
pub const MAGIC: &[u8; 8] = b"HFTWR01\x00";
/// The store's folder under the data folder.
pub const STORE: &str = "mimo_twr/references";

fn refused(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

/// The store's folder for the set `sha256`.
pub fn stored_folder(data_root: &Path, sha256: &str) -> PathBuf {
    data_root.join(STORE).join(sha256)
}

/// The folder a path names: the folder itself, or the folder of its sidecar.
fn folder_of(path: &Path) -> PathBuf {
    if path.file_name().and_then(|n| n.to_str()) == Some(SIDECAR) {
        path.parent().map(Path::to_path_buf).unwrap_or_default()
    } else {
        path.to_path_buf()
    }
}

/// A set read from its folder, with the sidecar as written.
pub struct ReadSet {
    pub set: ReferenceSet,
    pub sidecar: Value,
    pub folder: PathBuf,
}

/// Read and check the set in `path` (its folder or its sidecar).
pub fn read(path: &Path) -> Result<ReadSet, MethodError> {
    let folder = folder_of(path);
    let side_path = folder.join(SIDECAR);
    let text = std::fs::read_to_string(&side_path).map_err(|e| {
        MethodError::named(
            ErrorCode::NotFound,
            "reference_unreadable",
            format!(
                "{} could not be read ({e}); a reference set is a folder with {SIDECAR} and \
                 {BINARY}, as the analysis side's converter writes it.",
                side_path.display()
            ),
        )
    })?;
    let side: Value = serde_json::from_str(&text).map_err(|e| {
        refused(
            "reference_unreadable",
            format!("{} is not JSON: {e}.", side_path.display()),
        )
    })?;
    if side["format"] != FORMAT || side["version"].as_u64() != Some(FORMAT_VERSION) {
        return Err(refused(
            "reference_unreadable",
            format!(
                "{} is not a version {FORMAT_VERSION} {FORMAT} sidecar.",
                side_path.display()
            ),
        ));
    }
    let columns = side["columns"].as_array().cloned().unwrap_or_default();
    let names: Vec<String> = columns
        .iter()
        .map(|c| c["name"].as_str().unwrap_or_default().to_owned())
        .collect();
    let units: Vec<String> = columns
        .iter()
        .map(|c| c["unit"].as_str().unwrap_or_default().to_owned())
        .collect();
    let frames = side["frames"].as_u64().unwrap_or(0) as usize;
    let fs_hz = side["rate_hz"].as_f64().unwrap_or(f64::NAN);
    let sha = side["sha256"].as_str().unwrap_or_default().to_owned();
    let bin_path = folder.join(BINARY);
    let bytes = std::fs::read(&bin_path).map_err(|e| {
        refused(
            "reference_unreadable",
            format!("{} could not be read: {e}.", bin_path.display()),
        )
    })?;
    let width = names.len();
    let want = MAGIC.len() + 8 * width * frames;
    if bytes.len() != want || &bytes[..MAGIC.len().min(bytes.len())] != MAGIC {
        return Err(refused(
            "wrong_length",
            format!(
                "{} is {} bytes; {frames} frames of {width} columns after its magic are {want}.",
                bin_path.display(),
                bytes.len()
            ),
        ));
    }
    let digest = hex(&Sha256::digest(&bytes));
    if digest != sha {
        return Err(refused(
            "sha256_invalid",
            format!(
                "{} does not match the SHA-256 its sidecar records; it changed after it was \
                 written.",
                bin_path.display()
            ),
        )
        .with_detail(json!({"sha256": digest, "recorded": sha})));
    }
    let raw = &bytes[MAGIC.len()..];
    let mut cols: Vec<Vec<f64>> = vec![Vec::with_capacity(frames); width];
    for (k, b) in raw.as_chunks::<8>().0.iter().enumerate() {
        cols[k % width.max(1)].push(f64::from_le_bytes(*b));
    }
    let set = ReferenceSet {
        sha256: sha,
        fs_hz,
        frames,
        columns: names
            .into_iter()
            .zip(units)
            .zip(cols)
            .map(|((name, units), samples)| ReferenceColumn {
                name,
                units,
                samples,
            })
            .collect(),
    };
    set.validate().map_err(|e| {
        let mut err = refused(e.rule.as_str(), e.message.clone());
        if let Some(c) = &e.column {
            err = err.with_detail(json!({"column": c}));
        }
        err
    })?;
    Ok(ReadSet {
        set,
        sidecar: side,
        folder,
    })
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Import the set at `path` into the store under `data_root`: read and
/// checked, then copied once (a set already stored is left as it is). Its
/// facts.
pub fn import(data_root: &Path, path: &str) -> Result<Value, MethodError> {
    let given = Path::new(path);
    let r = read(given)?;
    let dest = stored_folder(data_root, &r.set.sha256);
    if !dest.join(SIDECAR).is_file() {
        let part = dest.with_extension("partial");
        let _ = std::fs::remove_dir_all(&part);
        let copy = || -> std::io::Result<()> {
            std::fs::create_dir_all(&part)?;
            std::fs::copy(r.folder.join(BINARY), part.join(BINARY))?;
            std::fs::copy(r.folder.join(SIDECAR), part.join(SIDECAR))?;
            if dest.exists() {
                std::fs::remove_dir_all(&part)?;
            } else {
                std::fs::rename(&part, &dest)?;
            }
            Ok(())
        };
        copy().map_err(|e| {
            refused(
                "reference_unwritable",
                format!(
                    "The set could not be stored in {}: {e}.",
                    dest.parent().unwrap_or(&dest).display()
                ),
            )
        })?;
    }
    Ok(facts(&r.set, path, &r.sidecar))
}

/// The set stored as `sha256`, read and checked again.
pub fn load(data_root: &Path, sha256: &str) -> Result<ReadSet, MethodError> {
    if sha256.len() != 64 || !sha256.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(MethodError::bad_params(
            "reference.sha256",
            "A reference set is named by its SHA-256, 64 lowercase hex digits.",
        ));
    }
    let folder = stored_folder(data_root, sha256);
    if !folder.join(SIDECAR).is_file() {
        return Err(MethodError::named(
            ErrorCode::NotFound,
            "reference_unknown",
            format!(
                "No reference set {sha256} is stored; import it with mimo_twr.reference.import."
            ),
        )
        .with_detail(json!({"sha256": sha256})));
    }
    let r = read(&folder)?;
    if r.set.sha256 != sha256 {
        return Err(refused(
            "sha256_invalid",
            format!(
                "The stored set under {sha256} names itself {}.",
                r.set.sha256
            ),
        ));
    }
    Ok(r)
}

fn about_mean(x: &[f64]) -> (f64, f64) {
    let n = x.len().max(1) as f64;
    let m = x.iter().sum::<f64>() / n;
    let peak = x.iter().fold(0.0f64, |a, v| a.max((v - m).abs()));
    let rms = (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / n).sqrt();
    (peak, rms)
}

/// The set's facts as the screens show them.
pub fn facts(set: &ReferenceSet, path: &str, sidecar: &Value) -> Value {
    json!({
        "reference": {
            "sha256": set.sha256,
            "rate_hz": num(set.fs_hz),
            "frames": set.frames,
            "columns": set.columns.iter().map(|c| {
                let (peak, rms) = about_mean(&c.samples);
                json!({"name": c.name, "unit": c.units, "peak": num(peak), "rms": num(rms)})
            }).collect::<Vec<_>>(),
            "path": path,
            "segment": sidecar.get("segment").cloned().unwrap_or(Value::Null),
            "conditioning": sidecar.get("conditioning").cloned().unwrap_or(Value::Null),
        }
    })
}

/// Write `set` as a reference set folder in `folder`: the converter's layout,
/// for tests and the golden run.
pub fn write(
    folder: &Path,
    fs_hz: f64,
    columns: &[(&str, &str, &[f64])],
) -> std::io::Result<String> {
    std::fs::create_dir_all(folder)?;
    let frames = columns.first().map_or(0, |c| c.2.len());
    let mut bytes = MAGIC.to_vec();
    for k in 0..frames {
        for c in columns {
            bytes.extend_from_slice(&c.2[k].to_le_bytes());
        }
    }
    let sha = hex(&Sha256::digest(&bytes));
    std::fs::write(folder.join(BINARY), &bytes)?;
    let side = json!({
        "format": FORMAT, "version": FORMAT_VERSION, "rate_hz": fs_hz, "frames": frames,
        "columns": columns.iter().map(|c| json!({"name": c.0, "unit": c.1})).collect::<Vec<_>>(),
        "segment": null, "conditioning": {}, "sha256": sha, "sources": [], "notes": [],
        "tool": "sds-control", "created_utc": "2026-11-29T00:00:00Z",
    });
    std::fs::write(
        folder.join(SIDECAR),
        serde_json::to_string_pretty(&side).unwrap_or_default(),
    )?;
    Ok(sha)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn tmp(tag: &str) -> PathBuf {
        let d = std::env::temp_dir().join(format!("hf_mtwr_ref_{tag}_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&d);
        d
    }

    fn burst(n: usize) -> Vec<f64> {
        (0..n)
            .map(|i| {
                let w = (std::f64::consts::PI * i as f64 / (n - 1) as f64).sin();
                w * w * (0.05 * i as f64).sin()
            })
            .collect()
    }

    #[test]
    fn mimo_twr_a_reference_set_imports_once_under_its_sha256_and_loads_again() {
        let root = tmp("store");
        let src = root.join("made");
        let a = burst(512);
        let b: Vec<f64> = a.iter().map(|v| -0.5 * v).collect();
        let sha = write(&src, 8192.0, &[("front", "g", &a), ("rear", "g", &b)]).unwrap();
        let f = import(&root.join("data"), src.to_str().unwrap()).unwrap();
        assert_eq!(f["reference"]["sha256"], sha.as_str());
        assert_eq!(f["reference"]["frames"], 512);
        assert_eq!(f["reference"]["columns"][1]["name"], "rear");
        // Through its sidecar as well, and a second import changes nothing.
        let again = import(&root.join("data"), src.join(SIDECAR).to_str().unwrap()).unwrap();
        assert_eq!(again["reference"]["sha256"], sha.as_str());
        let l = load(&root.join("data"), &sha).unwrap();
        assert_eq!(l.set.columns[0].samples, a);
        assert_eq!(l.set.columns[1].samples, b);
        let _ = std::fs::remove_dir_all(&root);
    }

    #[test]
    fn mimo_twr_a_reference_set_is_refused_by_its_rule() {
        let root = tmp("refuse");
        // Ends not at rest, naming the column.
        let mut a = burst(256);
        a[255] = 0.9;
        write(&root.join("ends"), 8192.0, &[("x", "g", &a)]).unwrap();
        let e = import(&root.join("data"), root.join("ends").to_str().unwrap()).unwrap_err();
        assert_eq!(e.reason, Some("ends_not_at_rest"), "{e:?}");
        assert_eq!(e.detail.as_ref().unwrap()["column"], "x");
        // A non-finite sample.
        let mut a = burst(256);
        a[100] = f64::NAN;
        write(&root.join("nan"), 8192.0, &[("x", "g", &a)]).unwrap();
        let e = import(&root.join("data"), root.join("nan").to_str().unwrap()).unwrap_err();
        assert_eq!(e.reason, Some("non_finite"), "{e:?}");
        // A file changed after it was written.
        let a = burst(256);
        write(&root.join("edit"), 8192.0, &[("x", "g", &a)]).unwrap();
        let p = root.join("edit").join(BINARY);
        let mut bytes = std::fs::read(&p).unwrap();
        bytes[100] ^= 1;
        std::fs::write(&p, bytes).unwrap();
        let e = import(&root.join("data"), root.join("edit").to_str().unwrap()).unwrap_err();
        assert_eq!(e.reason, Some("sha256_invalid"), "{e:?}");
        // A rate of zero.
        write(&root.join("rate"), 0.0, &[("x", "g", &a)]).unwrap();
        let e = import(&root.join("data"), root.join("rate").to_str().unwrap()).unwrap_err();
        assert_eq!(e.reason, Some("rate_invalid"), "{e:?}");
        // Nothing there, and an unknown digest.
        let e = import(&root.join("data"), root.join("none").to_str().unwrap()).unwrap_err();
        assert_eq!(e.reason, Some("reference_unreadable"));
        let e = load(&root.join("data"), &"0".repeat(64)).err().unwrap();
        assert_eq!(e.reason, Some("reference_unknown"));
        let _ = std::fs::remove_dir_all(&root);
    }
}
