//! A refresh of a model: the check after a test, kept beside the model it was made of
//! when the test article had drifted a little from it.
//!
//! The model itself is never written again. A refresh is a model of its own in a folder
//! beside it, `made_by` `refreshed`, whose `parent_model` is the model that was measured
//! and never another refresh. The entry of the model's ledger that made it names it in
//! `child_model`. So one model has one ledger, and every refresh is found from it.
//!
//! A test that loads the model runs from the newest refresh that covers the test, and
//! judges each check against both ([`crate::hold::Reading::by_both`]): against the
//! refresh, for what is new, and against the measurement, for how far the article has
//! gone from it in all. Many small steps cannot then add up to a change that nobody saw.

use crate::header::{Header, MadeBy};
use crate::ledger::{ActionKind, Entry, Ledger};
use crate::{ArticleModel, ModelError};
use std::path::{Path, PathBuf};

/// The folder of the refresh the run `run_uid` makes of the model in `model`.
pub fn folder(model: &Path, run_uid: &str) -> PathBuf {
    let mut name = model.as_os_str().to_owned();
    name.push(format!("-after-{run_uid}"));
    name.into()
}

/// Whether the model is a refresh. A test loads the model it was made of, and not the
/// refresh: loaded by itself, it would be the measurement every later check is judged by.
pub fn is_refresh(h: &Header) -> bool {
    h.provenance.made_by == MadeBy::Refreshed
}

/// A refresh as the ledger of its model names it.
#[derive(Clone, Debug, PartialEq)]
pub struct Named {
    /// Its entry in the ledger.
    pub seq: u64,
    pub run_uid: String,
    pub at_unix: f64,
    pub content_hash: String,
    pub folder: PathBuf,
}

impl Named {
    fn of(e: &Entry, model: &Path) -> Option<Named> {
        let hash = e.action.child_model.clone()?;
        (e.action.kind == ActionKind::BurstRefresh).then(|| Named {
            seq: e.seq,
            run_uid: e.run.run_uid.clone(),
            at_unix: e.time.unix,
            content_hash: hash,
            folder: folder(model, &e.run.run_uid),
        })
    }

    /// Read it and see that it is the one the ledger names.
    pub fn read(&self) -> Result<ArticleModel, ModelError> {
        let m = ArticleModel::read(&self.folder)?;
        if m.content_hash() == self.content_hash {
            return Ok(m);
        }
        Err(ModelError::Unavailable(format!(
            "{}: this is not the refresh entry {} of the ledger names",
            self.folder.display(),
            self.seq
        )))
    }
}

/// Every refresh of the model in the folder `model`, newest first.
pub fn all(ledger: &Ledger, model: &Path) -> Vec<Named> {
    let newest = ledger.entries.iter().rev();
    newest.filter_map(|e| Named::of(e, model)).collect()
}
