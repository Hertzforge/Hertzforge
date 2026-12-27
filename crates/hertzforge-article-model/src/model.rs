//! A model's folder: reading one, writing one, copying one.

use crate::header::{ArrayRef, Binary, Header, Level, Random};
use crate::json::{major_version, sha256, typed, Json};
use crate::{
    blocks, read_file, rules, Blocks, HermitianStack, MatrixStack, ModelError, C64, LONGEST_TEXT,
};
use hertzforge_capture::write_atomic;
use std::path::Path;

/// The block file's name in the folder.
pub const BINARY_FILE: &str = "model.bin";
/// The header's name in the folder. A folder without it is not a model.
pub const HEADER_FILE: &str = "model.json";
/// The first eight bytes of the block file.
pub const MAGIC: &[u8; 8] = b"HFMDL01\0";
/// The `format` this crate writes and reads.
pub const FORMAT: &str = "hertzforge-article-model/1";
/// The spectral convention of the stored matrices.
pub const CONVENTION: &str = "G = E[X X^H] per line";

const NAME: &str = "hertzforge-article-model";
const MAJOR: u64 = 1;
/// The highest minor version this crate knows every member of.
const MINOR: u64 = 2;

/// Whether a minor version is one this crate knows only in part.
pub(crate) fn is_newer(minor: u64) -> bool {
    minor > MINOR
}

/// A model as it was read, checked against its hashes and the format's rules. It
/// cannot be changed: a model measured again is a new model.
#[derive(Clone, Debug)]
pub struct ArticleModel {
    header: Header,
    /// The header as it was written, which the hash covers and a copy repeats.
    text: String,
    pub(crate) bytes: Vec<u8>,
    unknown: Vec<String>,
}

fn file_error(path: &Path, e: impl std::fmt::Display) -> ModelError {
    ModelError::File(format!("{}: {e}", path.display()))
}

/// Refuse a folder that already holds a model, or anybody's files.
fn refuse_existing(dir: &Path) -> Result<(), ModelError> {
    if dir.join(HEADER_FILE).exists() {
        return Err(ModelError::Exists(format!(
            "{}: the folder already holds a model, and a model is never written again; write to \
             another folder",
            dir.display()
        )));
    }
    // What the system hides, and the blocks of a writing that did not finish, are nobody's files.
    let ours = |name: &str| name.starts_with('.') || name == BINARY_FILE;
    let taken = std::fs::read_dir(dir).is_ok_and(|entries| {
        entries
            .flatten()
            .any(|e| !ours(&e.file_name().to_string_lossy()))
    });
    if taken {
        return Err(ModelError::Exists(format!(
            "{}: the folder already holds other files; write to a new or an empty folder",
            dir.display()
        )));
    }
    Ok(())
}

/// The block file first and the header last, so a folder with a header is whole.
fn write_files(dir: &Path, text: &str, bytes: &[u8]) -> Result<(), ModelError> {
    refuse_existing(dir)?;
    for (name, content) in [(BINARY_FILE, bytes), (HEADER_FILE, text.as_bytes())] {
        let path = dir.join(name);
        write_atomic(&path, content).map_err(|e| file_error(&path, e))?;
    }
    Ok(())
}

/// Write a model into the folder `dir` (created if needed) and return it as a
/// reader sees it.
///
/// The writer sets `format`, `format_minor`, `convention`, `binary` and
/// `content_hash`; whatever the header holds there is replaced. Everything a reader
/// refuses is refused here before a file is written, and so is a header that
/// contradicts itself or its arrays where a reader would take the writer's word.
pub fn write(dir: &Path, mut header: Header, blocks: Blocks) -> Result<ArticleModel, ModelError> {
    refuse_existing(dir)?;
    let bytes = blocks.into_bytes();
    header.format = FORMAT.into();
    // The lowest that has what the header holds, so that older software validates it.
    header.format_minor = match () {
        () if header.has_bands() => 2,
        () => u64::from(header.climb.is_some() || header.has_errors()),
    };
    header.convention = CONVENTION.into();
    header.binary = Binary {
        file: BINARY_FILE.into(),
        bytes: bytes.len() as u64,
        sha256: sha256(&bytes),
    };
    let text = |header: &Header| {
        serde_json::to_string_pretty(header)
            .map(|t| t + "\n")
            .map_err(|e| ModelError::Rule(format!("the header has no JSON form: {e}")))
    };
    // A number that is not finite would be written as null, and the hash is over
    // the text as a reader parses it, so the text is made, read back and hashed.
    header.content_hash = String::new();
    header.content_hash = Json::parse(&text(&header)?)?.content_hash();
    let model = ArticleModel::from_parts(text(&header)?, bytes)?;
    rules::writer(&model)?;
    write_files(dir, &model.text, &model.bytes)?;
    Ok(model)
}

/// Why `dir` is no model when it has no header, with the way on that there is.
fn no_header(dir: &Path) -> &'static str {
    if !dir.exists() {
        "there is no folder here: it was moved, renamed or deleted. Put it back, or name the \
         folder the model is in now"
    } else if dir.join("model").join(HEADER_FILE).is_file() {
        "there is no header here, so the folder is not a model. The folder \"model\" inside it is \
         one: name that"
    } else {
        "there is no header here, so the folder is not a model (its writing may not have finished)"
    }
}

impl ArticleModel {
    /// Read and check the model in the folder `dir`.
    pub fn read(dir: &Path) -> Result<Self, ModelError> {
        let path = dir.join(HEADER_FILE);
        let text = read_file(&path, LONGEST_TEXT).map_err(|e| match e.kind() {
            std::io::ErrorKind::NotFound => file_error(&path, no_header(dir)),
            _ => file_error(&path, e),
        })?;
        let text = String::from_utf8(text)
            .map_err(|_| ModelError::Json(format!("{}: it is not UTF-8", path.display())))?;
        let path = dir.join(BINARY_FILE);
        // Without its length in the header nothing is read, and the header is refused.
        let said = Json::parse(&text)?;
        let bytes = match said.get("binary").and_then(|b| b.get("bytes")) {
            Some(&Json::Number(most, _)) => {
                read_file(&path, most as u64).map_err(|e| file_error(&path, e))?
            }
            _ => Vec::new(),
        };
        Self::from_parts(text, bytes)
    }

    /// Check a header's text and its block file, wherever they were kept.
    pub fn from_parts(text: String, bytes: Vec<u8>) -> Result<Self, ModelError> {
        let root = Json::parse(&text)?;
        let major = major_version(&root, NAME)?;
        if major != MAJOR {
            return Err(ModelError::Version(format!(
                "the model is of major version {major} and this software reads {MAJOR}; open it \
                 with software that knows that version"
            )));
        }
        let found = root.content_hash();
        let stored = match root.get("content_hash") {
            Some(Json::Text(stored)) => stored.clone(),
            _ => return Err(ModelError::Rule(format!("{HEADER_FILE}: no content_hash"))),
        };
        if stored != found {
            return Err(ModelError::Hash {
                what: HEADER_FILE,
                stored,
                found,
            });
        }
        let (header, unknown): (Header, _) = typed(&root, HEADER_FILE)?;
        if !is_newer(header.format_minor) {
            refuse_unknown(&unknown)?;
        }
        rules::schema(&header)?;
        rules::binary(&header, &bytes)?;
        rules::structure(&header, &bytes)?;
        Ok(ArticleModel {
            header,
            text,
            bytes,
            unknown,
        })
    }

    /// The header.
    pub fn header(&self) -> &Header {
        &self.header
    }

    /// The header's text as it was written.
    pub fn text(&self) -> &str {
        &self.text
    }

    /// The model's name, `sha256:<hex>`.
    pub fn content_hash(&self) -> &str {
        &self.header.content_hash
    }

    /// The members this software does not know, by path. Only a model of a higher
    /// minor version has any; a caller says that they were ignored.
    pub fn unknown_members(&self) -> &[String] {
        &self.unknown
    }

    /// What a ledger entry names the model's setup by.
    pub fn setup_sha256(&self) -> Result<String, ModelError> {
        // From the text, so members this software does not know are covered.
        let root = Json::parse(&self.text)?;
        let setup = root.get("identity").and_then(|i| i.get("setup"));
        setup
            .map(Json::setup_hash)
            .ok_or_else(|| ModelError::Rule(format!("{HEADER_FILE}: no identity.setup")))
    }

    /// Whether the model is of a higher minor version than this software knows in
    /// full.
    pub fn is_newer(&self) -> bool {
        is_newer(self.header.format_minor)
    }

    /// Copy the model into the folder `dir`, byte for byte, so members this
    /// software does not know go with it and the copy has the same name.
    pub fn copy_to(&self, dir: &Path) -> Result<(), ModelError> {
        write_files(dir, &self.text, &self.bytes)
    }

    /// The doubles a pointer of this model names.
    pub fn f64s(&self, at: &ArrayRef) -> Result<Vec<f64>, ModelError> {
        blocks::f64s(&self.bytes, at, "array")
    }

    /// The complex values a pointer of this model names.
    pub fn c64s(&self, at: &ArrayRef) -> Result<Vec<C64>, ModelError> {
        blocks::c64s(&self.bytes, at, "array")
    }

    /// The 32-bit integers a pointer of this model names.
    pub fn i32s(&self, at: &ArrayRef) -> Result<Vec<i32>, ModelError> {
        blocks::i32s(&self.bytes, at, "array")
    }

    /// The bytes a pointer of this model names.
    pub fn u8s(&self, at: &ArrayRef) -> Result<Vec<u8>, ModelError> {
        blocks::u8s(&self.bytes, at, "array")
    }

    /// The matrix per line a pointer of this model names.
    pub fn matrix(&self, at: &ArrayRef) -> Result<MatrixStack, ModelError> {
        blocks::matrix(&self.bytes, at, "array")
    }

    /// Level `level`, whatever its kind.
    pub fn level(&self, level: usize) -> Result<&Level, ModelError> {
        self.header.levels.get(level).ok_or_else(|| {
            ModelError::Unavailable(format!(
                "the model has {} levels, numbered from 0, and no level {level}",
                self.header.levels.len()
            ))
        })
    }

    /// The random measurement of level `level`.
    pub fn random(&self, level: usize) -> Result<&Random, ModelError> {
        let kind = self.level(level)?.signal.kind;
        self.header.levels[level].random.as_ref().ok_or_else(|| {
            ModelError::Unavailable(format!(
                "level {level} is of kind {kind:?} and has no spectral matrices"
            ))
        })
    }

    /// `G_rr` of a random level: the full gauges with one another, in the order of
    /// `storage.full_gauges`.
    pub fn response_matrix(&self, level: usize) -> Result<HermitianStack, ModelError> {
        let at = &self.random(level)?.matrices.response;
        let n = self.header.storage.full_gauges.len();
        blocks::hermitian(&self.bytes, at, n, "response")
    }

    /// `G_dd` of a random level, in drive order.
    pub fn drive_matrix(&self, level: usize) -> Result<HermitianStack, ModelError> {
        let at = &self.random(level)?.matrices.drive;
        blocks::hermitian(&self.bytes, at, self.header.drives().len(), "drive")
    }

    /// `G_rd` of a random level as it is stored: every gauge by every drive, with
    /// the level's delay still in it.
    pub fn cross_matrix(&self, level: usize) -> Result<MatrixStack, ModelError> {
        blocks::matrix(&self.bytes, &self.random(level)?.matrices.cross, "cross")
    }

    /// `G_rr` of a random level with the drives off, when it was measured.
    pub fn noise_matrix(&self, level: usize) -> Result<Option<HermitianStack>, ModelError> {
        let n = self.header.storage.full_gauges.len();
        let at = self.random(level)?.matrices.noise.as_ref();
        at.map(|at| blocks::hermitian(&self.bytes, at, n, "noise"))
            .transpose()
    }

    /// Each gauge's autospectrum at a random level, a value per line. `None` for a
    /// gauge whose autospectrum is not stored, which is not a zero.
    pub fn autospectra(&self, level: usize) -> Result<Vec<Option<Vec<f64>>>, ModelError> {
        let m = &self.random(level)?.matrices;
        self.diagonals(Some(&m.response), m.response_diagonal.as_ref())
    }

    /// Each gauge's noise floor at a random level: its autospectrum with the drives
    /// off. `None` where it is not stored.
    pub fn noise_autospectra(&self, level: usize) -> Result<Vec<Option<Vec<f64>>>, ModelError> {
        let m = &self.random(level)?.matrices;
        self.diagonals(m.noise.as_ref(), m.noise_diagonal.as_ref())
    }

    /// One autospectrum per gauge, from the packed matrix of the full gauges or the
    /// array of the diagonal ones.
    fn diagonals(
        &self,
        full: Option<&ArrayRef>,
        diagonal: Option<&ArrayRef>,
    ) -> Result<Vec<Option<Vec<f64>>>, ModelError> {
        let storage = &self.header.storage;
        let n = storage.full_gauges.len();
        let packed = full.map(|at| self.c64s(at)).transpose()?;
        let single = diagonal.map(|at| self.f64s(at)).transpose()?;
        let column = |list: &[u32], channel| list.iter().position(|&c| c == channel);
        let gauges = self.header.gauges();
        let of = |channel: u32| -> Option<Vec<f64>> {
            if let Some(i) = column(&storage.full_gauges, channel) {
                let k = HermitianStack::packed_index(n, i, i);
                let lines = packed.as_ref()?.chunks_exact(HermitianStack::packed_len(n));
                return Some(lines.map(|line| line[k].re).collect());
            }
            let i = column(&storage.diagonal_gauges, channel)?;
            let lines = single.as_ref()?.chunks_exact(storage.diagonal_gauges.len());
            Some(lines.map(|line| line[i]).collect())
        };
        Ok(gauges.iter().map(|row| of(row.channel)).collect())
    }
}

/// Refuse members the format does not have at a version known in full.
pub(crate) fn refuse_unknown(unknown: &[String]) -> Result<(), ModelError> {
    crate::need(unknown.is_empty(), || {
        format!(
            "{} is not a member the format has at this version, or is null where it should be \
             left out",
            unknown.join(", ")
        )
    })
}
