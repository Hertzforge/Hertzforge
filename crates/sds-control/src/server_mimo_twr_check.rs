//! `laws.check` of a MIMO TWR law: the routing and the method, the runs
//! themselves in [`crate::mimo_twr::law_check`].

use super::{Conn, Service};
use crate::mimo_twr::laws as tlaws;
use crate::protocol::{self, MethodError};
use hertzforge_random_laws::LawWorld;
use serde_json::{json, Map, Value};
use std::sync::Arc;
use std::time::Duration;

/// The law host's budget for one call of a law file during the check: the
/// run's (`mimo_twr.arm`'s).
const CHECK_HOST_BUDGET: Duration = Duration::from_secs(10);

impl Service {
    /// The catalog id of the MIMO TWR law `laws.check` names: a law file of
    /// the `twr_mimo` world by its `id` or the `path` of its file (imported
    /// first, for the controller only), or a built-in by its `id` with
    /// `"world": "twr_mimo"` (built-in names are shared with other worlds).
    /// `None` when it names no MIMO TWR law.
    pub(super) async fn mimo_twr_law_id(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Option<String> {
        let id = params.get("id").and_then(Value::as_str).map(str::to_owned);
        let path = params
            .get("path")
            .and_then(Value::as_str)
            .map(str::to_owned);
        let named_world = params.get("world").and_then(Value::as_str) == Some("twr_mimo");
        if path.is_some() {
            let inner = self.inner.lock().await;
            if id.is_some() || inner.session.require_controller(conn.id).is_err() {
                return None;
            }
        }
        self.with_catalog(move |cat| {
            let id = match (id, path) {
                (Some(id), None) => id,
                (None, Some(p)) => crate::laws::import(cat, &p)?["law"]["id"]
                    .as_str()
                    .unwrap_or_default()
                    .to_owned(),
                _ => return Ok(None),
            };
            let builtin =
                named_world && hertzforge_mimo_twr::BUILTIN_LAW_IDS.contains(&id.as_str());
            Ok(
                (builtin || cat.entry(&id).is_some_and(|e| e.world == LawWorld::TwrMimo))
                    .then_some(id),
            )
        })
        .await
        .ok()
        .flatten()
    }

    /// `laws.check` of a MIMO TWR law: every case of the laws crate's check
    /// its manifest accepts, each a whole run on the simulator, one
    /// `laws.check` event as each starts and as it ends. A law file's verdicts
    /// are recorded against its exact file at this world's check version; a
    /// built-in's are reported and not recorded.
    pub(super) async fn mimo_twr_laws_check(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        use crate::mimo::law_check::{bad_choice, not_recorded, now_rfc3339, CheckSlot};
        let id = protocol::named_str(params, "id")?
            .map(str::to_owned)
            .ok_or_else(|| {
                MethodError::bad_params("id", "Checking a law needs its catalog \"id\".")
            })?;
        let given = match params.get("params") {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(m)) => m.clone(),
            Some(_) => {
                return Err(MethodError::bad_params(
                    "params",
                    "\"params\" is an object of parameter values by key.",
                ))
            }
        };
        {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            inner.run_active()?;
        }
        let law_id = id.clone();
        let (facts, factory) = self
            .with_catalog(move |cat| {
                let facts = tlaws::facts(cat, &law_id)?;
                tlaws::check_params(&facts, &given).map_err(|why| bad_choice(&law_id, &why))?;
                let params = crate::mimo::adapter::params_of(&facts.params, &given);
                let factory =
                    hertzforge_mimo_twr_laws::resolve(cat, &law_id, params, CHECK_HOST_BUDGET)
                        .map_err(|e| bad_choice(&law_id, &e.to_string()))?;
                Ok((facts, factory))
            })
            .await?;
        let _slot = CheckSlot::take()?;
        let svc = self.clone();
        let check_id = facts.id.clone();
        let (verdicts, lines) = tokio::task::spawn_blocking(move || {
            crate::mimo_twr::law_check::run_check(&check_id, factory, &mut |event| {
                svc.emit("laws.check", event);
            })
        })
        .await
        .map_err(|e| MethodError::internal(format!("the law check failed: {e}")))?;
        // A built-in law's result is recorded as a law file's is, under its
        // check identity: the hardware gate reads it the same way.
        let recorded = true;
        let id = facts.id.clone();
        let sha = if facts.builtin {
            hertzforge_mimo_twr_laws::facts::builtin_check_sha256(&id)
                .ok_or_else(|| MethodError::internal("a built-in law has no check identity"))?
        } else {
            id.clone()
        };
        let v2 = verdicts.clone();
        let law = self
            .with_catalog(move |cat| {
                if recorded {
                    let record =
                        hertzforge_mimo_twr_laws::check::check_record(&sha, &now_rfc3339(), &v2);
                    cat.record_check(&record)
                        .map_err(|e| not_recorded(&e.to_string()))?;
                }
                tlaws::list(cat)
                    .into_iter()
                    .find(|l| l["id"] == id.as_str())
                    .ok_or_else(|| MethodError::internal("the checked law left the catalog"))
            })
            .await?;
        Ok(json!({
            "law": law,
            "report": crate::mimo_twr::law_check::report_json(&verdicts, lines, recorded),
        }))
    }
}
