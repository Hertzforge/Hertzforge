//! The newest refresh of a loaded model that covers the test: what the run starts from,
//! and the second thing its checks are judged by
//! ([`hertzforge_article_model::refresh`]).

use super::{alarms_json, read_ledger, real_folder, Loaded, Measured};
use crate::protocol::MethodError;
use hertzforge_article_model::hold::{HoldReason, Reading};
use hertzforge_article_model::refresh::{all, Named};
use hertzforge_article_model::ArticleModel;
use serde_json::{json, Value};
use std::sync::Arc;

#[derive(Debug, Clone)]
pub(super) struct Refresh {
    named: Named,
    pub(super) on: Loaded,
}

/// The refresh in use, and why a newer one is not.
#[derive(Debug, Clone, Default)]
pub(super) struct Refreshes {
    pub(super) used: Option<Arc<Refresh>>,
    problem: Option<String>,
}

impl Refreshes {
    /// Look through the ledger of the model `of` stands for, newest first. One that does
    /// not cover this test is another test's; one that cannot be read is said.
    pub(super) fn find(
        of: &Loaded,
        read: impl Fn(&ArticleModel, &Named) -> Result<Loaded, MethodError>,
    ) -> Refreshes {
        let path = &of.request.path;
        let mut found = Refreshes::default();
        let Ok(Some(ledger)) = read_ledger(path, &of.content_hash) else {
            return found;
        };
        for named in all(&ledger, &real_folder(path)) {
            match named.read() {
                Ok(m) => {
                    let on = read(&m, &named);
                    if let Some(mut on) = on.ok().filter(|on| on.covers(of)) {
                        (on.gates, on.standing) = (of.gates, of.standing.clone());
                        // What the model does not hold is not checked, whatever a refresh has.
                        on.left_out.clone_from(&of.left_out);
                        found.used = Some(Arc::new(Refresh { named, on }));
                        break;
                    }
                }
                Err(e) if found.problem.is_none() => {
                    found.problem = Some(format!(
                        "The refresh of entry {} of the ledger is not used: {e}.",
                        named.seq
                    ));
                }
                Err(_) => {}
            }
        }
        found
    }

    pub(super) fn json(&self) -> Value {
        let used = self.used.as_ref().map(|r| {
            let n = &r.named;
            json!({"seq": n.seq, "run_uid": n.run_uid, "at_unix": n.at_unix,
                   "content_hash": n.content_hash, "path": n.folder.display().to_string()})
        });
        json!({"used": used, "problem": self.problem})
    }

    /// `measured` against the refresh, beside its `reading` against the model as it was
    /// measured: the one the run goes by, and what is shown of the refresh's.
    pub(super) fn by_both(
        &self,
        reading: Reading,
        measured: Option<&Measured>,
        earlier_hold: Vec<HoldReason>,
    ) -> (Reading, Option<Value>) {
        let read = self.used.as_ref().zip(measured);
        let read = read.and_then(|(r, m)| Some((r, r.on.judge(m).ok()?)));
        let Some((r, read)) = read else {
            return (reading, None);
        };
        let judged = &read;
        let j = &judged.judgment;
        let shown = json!({"seq": r.named.seq, "content_hash": r.named.content_hash,
                           "verdict": j.verdict, "would_read": judged.would_read, "reading": j.reading,
                           "decided": j.decided(),
                           "alarms": alarms_json(j)});
        let since = r.on.reading(&read, None, None, earlier_hold);
        let reading = reading.by_both(Some((&r.named, since)));
        let mut shown = shown;
        shown["decides"] = json!(reading.both.as_ref().is_some_and(|b| b.decides.is_some()));
        (reading, Some(shown))
    }
}
