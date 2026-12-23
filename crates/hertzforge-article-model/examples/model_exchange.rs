//! Reads or writes an article model for another program to compare with.
//!
//! ```text
//! model_exchange read FOLDER
//! model_exchange write FROM TO
//! ```
//!
//! `read` checks the model in FOLDER, both hashes included, and prints as one JSON object its
//! hash, the level a reader takes and, for each random level, what is formed from its matrices.
//! `write` takes the model in FROM apart, writes it again into the new folder TO with this crate's
//! writer and prints the same of what it wrote. `tests/test_article_model_rust.py` compares both
//! with the Python side's own.

use hertzforge_article_model::{write, ArticleModel, C64};
use serde_json::{json, Value};
use std::path::Path;

#[path = "../tests/common/mod.rs"]
mod common;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let args: Vec<&str> = args.iter().map(String::as_str).collect();
    let model = match args[..] {
        ["read", folder] => ArticleModel::read(Path::new(folder))?,
        ["write", from, to] => {
            let from = ArticleModel::read(Path::new(from))?;
            write(Path::new(to), from.header().clone(), common::rebuilt(&from))?
        }
        _ => return Err("give read FOLDER or write FROM TO".into()),
    };
    println!("{}", formed(&model)?);
    Ok(())
}

/// What the model forms, each array flat and row by row. A value that is not formed is null.
fn formed(model: &ArticleModel) -> Result<Value, Box<dyn std::error::Error>> {
    let mut levels = Vec::new();
    for (level, reached) in model.random_levels() {
        let response = model.response(level)?;
        let controlled = model.controlled_response(level)?;
        levels.push(json!({
            "level": level,
            "reached_db": reached,
            "source": response.source,
            "frf": parts(response.frf.data()),
            "controlled": parts(controlled.frf.data()),
            "multiple_coherence": model.multiple_coherence(level)?,
            "ordinary_coherence": model.ordinary_coherence(level)?,
        }));
    }
    Ok(json!({
        "content_hash": model.content_hash(),
        "binary_sha256": model.header().binary.sha256,
        "highest_level": model.highest_level()?,
        "levels": levels,
    }))
}

/// Real and imaginary parts in turn.
fn parts(values: &[C64]) -> Vec<f64> {
    values.iter().flat_map(|x| [x.re, x.im]).collect()
}
