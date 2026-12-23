//! What the test files share: the golden model, a way to take one apart and put it
//! back together, and scratch folders.
#![allow(dead_code)]

use hertzforge_article_model::{content_hash, ArrayRef, ArticleModel, Blocks, DType, Header};
use serde_json::Value;
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};

pub fn golden_dir() -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden")
}

pub fn golden() -> ArticleModel {
    ArticleModel::read(&golden_dir().join("article_model")).unwrap()
}

/// The golden model with partial storage, transformations, directions no level
/// measured, and a sine and a pulse level.
pub fn golden_partial() -> ArticleModel {
    ArticleModel::read(&golden_dir().join("article_model_partial")).unwrap()
}

/// A folder of this test's own, gone when the value is dropped.
pub struct Scratch(pub PathBuf);

impl Scratch {
    pub fn new(name: &str) -> Self {
        let dir = std::env::temp_dir().join(format!("hf-model-{}-{name}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        Scratch(dir)
    }

    pub fn at(&self, name: &str) -> PathBuf {
        self.0.join(name)
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

/// Every pointer in a header.
pub fn pointers(value: &Value, out: &mut Vec<ArrayRef>) {
    match value {
        Value::Object(o) if o.contains_key("dtype") => {
            out.push(serde_json::from_value(value.clone()).unwrap());
        }
        Value::Object(o) => o.values().for_each(|v| pointers(v, out)),
        Value::Array(a) => a.iter().for_each(|v| pointers(v, out)),
        _ => {}
    }
}

/// A model's arrays decoded and added again in the order they were stored.
pub fn rebuilt(m: &ArticleModel) -> Blocks {
    rebuilt_with(m, None)
}

/// The same with other values in the integer array `swap` points at.
pub fn rebuilt_with(m: &ArticleModel, swap: Option<(&ArrayRef, &[i32])>) -> Blocks {
    let mut all = Vec::new();
    pointers(&serde_json::to_value(m.header()).unwrap(), &mut all);
    let all: BTreeMap<u64, ArrayRef> = all.into_iter().map(|p| (p.offset, p)).collect();
    let mut blocks = Blocks::new();
    for p in all.values() {
        let again = match p.dtype {
            DType::F8 => blocks.f64s(&p.shape, &m.f64s(p).unwrap()),
            DType::C16 => blocks.c64s(&p.shape, &m.c64s(p).unwrap()),
            DType::I4 => match swap {
                Some((at, values)) if at == p => blocks.i32s(&p.shape, values),
                _ => blocks.i32s(&p.shape, &m.i32s(p).unwrap()),
            },
            DType::U1 => blocks.u8s(&p.shape, &m.u8s(p).unwrap()),
        };
        assert_eq!(&again.unwrap(), p);
    }
    blocks
}

/// The golden model's header as JSON, changed and hashed again, so a test reaches
/// the rule behind the hash.
pub fn changed(change: impl FnOnce(&mut Value)) -> Result<ArticleModel, String> {
    let m = golden();
    let mut header: Value = serde_json::from_str(m.text()).unwrap();
    change(&mut header);
    let bytes = rebuilt(&m).bytes().to_vec();
    parts(header, bytes)
}

/// The same with the block file changed too.
pub fn parts(mut header: Value, bytes: Vec<u8>) -> Result<ArticleModel, String> {
    header["binary"]["sha256"] = hertzforge_article_model::sha256(&bytes).into();
    header["binary"]["bytes"] = bytes.len().into();
    header["content_hash"] = content_hash(&header.to_string()).unwrap().into();
    ArticleModel::from_parts(header.to_string(), bytes).map_err(|e| e.to_string())
}

/// The golden header as types, to change and write.
pub fn header() -> Header {
    golden().header().clone()
}
