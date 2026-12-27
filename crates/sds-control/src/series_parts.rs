//! The two steps of a series that other parts of Hertzforge carry out: finding the
//! article's model, and tailoring a test to it. [`Prepared`] stands in for both on the
//! simulator and reads what they would give from a folder. docs/series.md ("What Is
//! Prepared") says what the real ones must provide.

use crate::series::runner::{words, ModelReport};
use crate::series::{Outcome, Tailored};
use crate::series_record::read_json;
use hertzforge_article_model::header::MadeBy;
use hertzforge_article_model::ledger::Verdict;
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
        closing: h.closing_verdict(),
        highest_db: Some(h.validity.highest.overall_db),
    })
}

/// What a person is told before they sign for the model in `folder`, when Model Finder did not
/// find the article after its climb as it was before.
pub fn closing_words(folder: &Path) -> Option<String> {
    let model = match ArticleModel::read(folder) {
        Ok(m) => m,
        Err(e) => return Some(format!("The model cannot be read: {e}")),
    };
    let h = model.header();
    let read = match h.closing_verdict() {
        Some(Verdict::Current) => return None,
        Some(v) => format!("read {}", words(v)),
        None if h.provenance.made_by == MadeBy::ModelFinder => "was not made".into(),
        None => return None,
    };
    Some(format!(
        "The closing check of the climb that measured this model {read}: the article was not shown \
         to be after the climb what it was before it. The series does not stop for that, so decide \
         here whether to use this model or to measure the article again."
    ))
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
    use hertzforge_article_model::header::{BandNotJudged, ClimbClosing};

    /// Told nothing of it, the report of a series said that the model had no closing check.
    #[test]
    fn a_stored_model_says_how_its_own_closing_survey_read() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let of = |name: &str| report(&golden.join(name)).unwrap().closing;
        assert_eq!(of("article_model"), Some(Verdict::Current));
        assert_eq!(of("article_model_partial"), None);
        // Said before the signature only where it was not Current, and only of a climb.
        assert_eq!(closing_words(&golden.join("article_model_climb")), None);
        assert_eq!(closing_words(&golden.join("article_model_partial")), None);
    }

    /// The bands that are left read Current, and the survey that set the others aside was not
    /// judged.
    #[test]
    fn a_closing_survey_that_noise_left_not_judged_does_not_read_current() {
        let climb =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/article_model_climb");
        let mut h = ArticleModel::read(&climb).unwrap().header().clone();
        assert_eq!(h.closing_verdict(), Some(Verdict::Current));
        h.surveys.closing_reading.as_mut().unwrap().bands_not_judged = Some(vec![BandNotJudged {
            center_hz: 100.0,
            value: 0.2,
            noise: 0.2,
            whole: true,
            gauges: None,
            modes: Some(vec![1]),
        }]);
        assert_eq!(h.closing_verdict(), Some(Verdict::Current));
        h.climb.as_mut().unwrap().closing_state = Some(ClimbClosing::NotJudged);
        assert_eq!(h.closing_verdict(), Some(Verdict::NotJudgedBurst));
    }
}
