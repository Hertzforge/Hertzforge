//! The two steps of a series that other parts of Hertzforge carry out: finding the
//! article's model, and tailoring a test to it. [`Prepared`] stands in for both on the
//! simulator and reads what they would give from a folder. docs/series.md ("What Is
//! Prepared") says what the real ones must provide.

use crate::series::runner::ModelReport;
use crate::series::{Outcome, Tailored};
use crate::series_record::read_json;
use hertzforge_article_model::ArticleModel;
use serde_json::Value;
use std::path::{Path, PathBuf};

/// Called on a thread that may wait. `at` is the folder the series was prepared in, and a
/// test is its place in the series, from 0.
pub trait SeriesParts: Send + Sync {
    /// The series to run (`hertzforge-series-run/1`).
    fn series(&self, at: &Path) -> Result<Value, String>;
    /// Whether a series is `series.json` in its folder.
    fn in_files(&self) -> bool {
        false
    }
    /// Run Model Finder: `Model`, `Abrupt`, `Ended` or `Failed`.
    fn find_model(&self, at: &Path, setup: &Value, ceiling_percent: f64) -> Outcome;
    /// The folder of the article model with this content hash.
    fn model(&self, at: &Path, content_hash: &str) -> Result<PathBuf, String>;
    /// Tailor a test to the model.
    fn tailor(&self, at: &Path, test: usize, model_hash: &str) -> Result<Tailored, String>;
    /// The test's revision as it is now.
    fn revision(&self, at: &Path, test: usize) -> Result<Tailored, String>;
}

/// What the series is told of the model in `folder`, with how its own closing survey read.
pub fn report(folder: &Path) -> Result<ModelReport, String> {
    let model = ArticleModel::read(folder).map_err(|e| e.to_string())?;
    let h = model.header();
    Ok(ModelReport {
        content_hash: model.content_hash().to_owned(),
        source: h.provenance.source,
        design: h.identity.design.name.clone(),
        unit: h.identity.unit.as_ref().map(|u| u.serial.clone()),
        closing: (h.surveys.closing_reading.as_ref()).map(|r| h.surveys.gates.judge(r)),
        highest_db: Some(h.validity.highest.overall_db),
    })
}

/// The stand-in: `series.json`, the model in `model/`, the revision of test `n` (from 1) in
/// `revisions/<n>.json`, and `model_finder.json`, `{"closing": <verdict>}` or `{"abrupt":
/// <words>}`, for a series that asks for Model Finder. Nothing is measured or tailored.
pub struct Prepared;

impl SeriesParts for Prepared {
    fn in_files(&self) -> bool {
        true
    }

    fn series(&self, at: &Path) -> Result<Value, String> {
        read_json(&at.join("series.json"))
    }

    fn find_model(&self, at: &Path, _: &Value, _: f64) -> Outcome {
        let found = || -> Result<Outcome, String> {
            let said = read_json(&at.join("model_finder.json"))?;
            if let Some(why) = said["abrupt"].as_str() {
                return Ok(Outcome::Abrupt { why: why.into() });
            }
            let closing = serde_json::from_value(said["closing"].clone())
                .map_err(|e| format!("model_finder.json: {e}"))?;
            let model = report(&at.join("model"))?;
            Ok(Outcome::Model(ModelReport { closing, ..model }))
        };
        found().unwrap_or_else(|why| Outcome::Failed { why })
    }

    fn model(&self, at: &Path, content_hash: &str) -> Result<PathBuf, String> {
        let folder = at.join("model");
        let found = ArticleModel::read(&folder).map_err(|e| e.to_string())?;
        if found.content_hash() == content_hash {
            Ok(folder)
        } else {
            Err(format!(
                "{} holds model {}, not {content_hash}",
                folder.display(),
                found.content_hash()
            ))
        }
    }

    fn tailor(&self, at: &Path, test: usize, _: &str) -> Result<Tailored, String> {
        self.revision(at, test)
    }

    fn revision(&self, at: &Path, test: usize) -> Result<Tailored, String> {
        let path = at.join("revisions").join(format!("{}.json", test + 1));
        serde_json::from_value(read_json(&path)?).map_err(|e| format!("{}: {e}", path.display()))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_article_model::ledger::Verdict;

    /// Told nothing of it, the report of a series said that the model had no closing check.
    #[test]
    fn a_stored_model_says_how_its_own_closing_survey_read() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let of = |name: &str| report(&golden.join(name)).unwrap().closing;
        assert_eq!(of("article_model"), Some(Verdict::Current));
        assert_eq!(of("article_model_partial"), None);
    }
}
