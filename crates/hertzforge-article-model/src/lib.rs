//! `hertzforge-article-model`: the article model, a stored measurement of how a
//! test article answers its drives at one or more rising response levels, on the
//! station and setup its tests will use.
//!
//! `docs/article-model.md` is the format: a folder with a JSON header
//! (`model.json`) and one block of arrays (`model.bin`), named by a hash of its
//! content, written once and never edited. This crate holds:
//!
//! - [`ArticleModel`]: a model read from its folder, with both hashes and every
//!   rule of the format checked, and [`write()`], which makes one;
//! - [`header`]: the header as types, and [`Blocks`], the block file as it is put
//!   together;
//! - [`response`]: what is formed from the stored matrices: a level's frequency
//!   response with the directions it measured and the ones it carries, its
//!   coherence, and both on a coarser grid;
//! - [`adapt`]: a level on a test module's own lines and in its own form;
//! - [`select`]: which level to read, and whether a request is inside what was
//!   measured;
//! - [`check`]: whether a response measured now still matches the stored one;
//! - [`delay`]: the one delay common to two measurements;
//! - [`compare`]: two identities side by side, item by item;
//! - [`ledger`]: the append-only record of the checks made of a model;
//! - [`hold`]: a model in a run: what a verdict allows and what waits for a person;
//! - [`refresh`]: the checks after a test that are kept beside a model that drifted.
//!
//! Spectral matrices are in the convention of `hertzforge-sdm`, `G = E[X X^H]` per
//! line. Nothing here drives an output or decides whether a test may run: it says
//! what was measured and how two records differ, and the caller decides.

#![forbid(unsafe_code)]

use std::fmt;

pub mod adapt;
pub mod apart;
mod blocks;
pub mod check;
pub mod compare;
pub mod delay;
pub mod header;
pub mod hold;
pub mod holds;
mod json;
pub mod ledger;
mod model;
pub mod refresh;
pub mod response;
mod rules;
pub mod select;

pub use blocks::Blocks;
pub use compare::{compare, IdentityComparison, IdentityRecord};
pub use header::{ArrayRef, DType, Header};
pub use json::{canonical_form, content_hash, sha256};
pub use ledger::Ledger;
pub use model::{write, ArticleModel, BINARY_FILE, CONVENTION, FORMAT, HEADER_FILE, MAGIC};
pub use response::{ControlledResponse, LevelOnGrid, LevelResponse};
pub use select::{Coverage, Request};

pub use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

/// The longest header or ledger that is read, bytes.
pub(crate) const LONGEST_TEXT: u64 = 64 << 20;

/// Read a file of at most `most` bytes. Only a file is opened: a pipe would never end the
/// read, and a device or a file of the wrong kind could fill the memory.
pub(crate) fn read_file(path: &std::path::Path, most: u64) -> std::io::Result<Vec<u8>> {
    let meta = std::fs::metadata(path)?;
    let refuse = |words: String| Err(std::io::Error::other(words));
    if !meta.is_file() {
        return refuse("it is not a file".into());
    }
    if meta.len() > most {
        return refuse(format!(
            "it is {} bytes long, and it should be no longer than {most}",
            meta.len()
        ));
    }
    std::fs::read(path)
}

/// [`read_file`] of a text.
pub(crate) fn read_text(path: &std::path::Path) -> std::io::Result<String> {
    String::from_utf8(read_file(path, LONGEST_TEXT)?)
        .map_err(|_| std::io::Error::other("it is not UTF-8"))
}

/// Why a model or a ledger was refused, or a quantity could not be formed.
#[derive(Clone, Debug, PartialEq)]
pub enum ModelError {
    /// A file could not be read or written.
    File(String),
    /// The text is not JSON the format accepts.
    Json(String),
    /// Another format, or a major version this software does not read.
    Version(String),
    /// A stored hash is not the hash of what is there.
    Hash {
        what: &'static str,
        stored: String,
        found: String,
    },
    /// The header or an array breaks a rule of the format.
    Rule(String),
    /// There is a model, or a ledger, here already.
    Exists(String),
    /// What was asked for is not in the model or cannot be formed from it.
    Unavailable(String),
}

impl fmt::Display for ModelError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            ModelError::Json(s) => write!(f, "the text is not JSON this format accepts: {s}"),
            ModelError::Hash {
                what,
                stored,
                found,
            } => write!(
                f,
                "{what}: the hash is {found} but the header records {stored}; it was changed or \
                 damaged after it was written"
            ),
            ModelError::File(s)
            | ModelError::Version(s)
            | ModelError::Rule(s)
            | ModelError::Exists(s)
            | ModelError::Unavailable(s) => f.write_str(s),
        }
    }
}

impl std::error::Error for ModelError {}

/// `Err` with a broken rule unless `ok`.
fn need(ok: bool, what: impl FnOnce() -> String) -> Result<(), ModelError> {
    if ok {
        Ok(())
    } else {
        Err(ModelError::Rule(what()))
    }
}
