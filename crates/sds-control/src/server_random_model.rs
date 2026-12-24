//! A stored model in Random (schema/PROTOCOL.md, "Random Stored Models"): stored from a
//! run's own identification, looked at, given to a run before it is armed, checked, and
//! gone on with by a person.

use super::{Conn, Service};
use crate::mimo::model::{refuse_refresh, station_of, stored_json, LoadRequest, Stated};
use crate::protocol::{self, MethodError};
use crate::random::model::{self as rmodel, InFront};
use crate::random::run::{model_not_now, Cmd};
use crate::random::view::{self, RunView, State};
use crate::random::RandomRun;
use crate::stored_model::{refused, Loaded};
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;

/// How long a request may wait for the run thread: behind a segment of the burst or a
/// control loop, or behind the gate an acknowledged model goes through.
const RUN_WAIT: Duration = Duration::from_secs(60);

/// What `random.model.load` takes. A check after the run is not offered here: a Random
/// run gives its station back when it ends.
pub(super) const LOAD: &[&str] = &[
    "path",
    "content_hash",
    "mode",
    "level",
    "identity",
    "untouched",
    "refresh",
];

fn text(params: &Map<String, Value>, key: &str, words: &str) -> Result<String, MethodError> {
    protocol::named_str(params, key)?
        .map(str::trim)
        .filter(|p| !p.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| MethodError::bad_params(key, words))
}

async fn off_thread<T: Send + 'static>(
    f: impl FnOnce() -> Result<T, MethodError> + Send + 'static,
) -> Result<T, MethodError> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|e| MethodError::internal(format!("the model task failed: {e}")))?
}

/// Why no model can be loaded onto this run now.
fn not_now(v: &RunView) -> Option<MethodError> {
    (!matches!(v.state, State::Configured | State::Blocked)).then(|| model_not_now(v))
}

impl Service {
    /// The run's setup, and the channel table and the station as they stand.
    async fn in_front(&self, run: &RandomRun) -> InFront {
        let inner = self.inner.lock().await;
        let class = inner.stations.class();
        let selection = inner.stations.selected();
        let listed = inner.stations.devices();
        let devices: Vec<Value> = selection
            .devices()
            .into_iter()
            .map(|id| {
                let d = listed.iter().find(|d| d.id == id);
                json!({"id": id, "model": d.map(|d| d.product.clone()),
                       "serial": d.map(|d| d.serial.clone())})
            })
            .collect();
        InFront {
            run_id: run.id.clone(),
            cfg: run.setup().clone(),
            table: inner.table.table.clone(),
            station: station_of(&json!({"kind": selection.kind(), "devices": devices,
                "experimental": hertzforge_station::is_experimental(class)})),
        }
    }

    pub(super) async fn random_model_store(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let path = PathBuf::from(text(
            params,
            "path",
            "Name the model's folder with \"path\".",
        )?);
        let run = self.controlled_run(conn).await?;
        let own = run.shared.own.lock().ok().and_then(|o| o.clone());
        let Some(own) = own else {
            let v = run.view();
            let held = v.model.as_ref().is_some_and(|m| m["held"] == true);
            return Err(if held {
                refused(
                    "model_held",
                    "This run holds a stored model and measured no identification of its own, so \
                     there is nothing new to save.",
                )
            } else {
                super::wrong_state(
                    &v,
                    "Storing a model (no identification has been measured in this run yet)",
                )
            });
        };
        let by = self.sender(conn).await;
        let stated = Stated::parse(params, &own.cfg.article)?;
        let model = off_thread(move || {
            let m = rmodel::store(&path, &own, &stated)?;
            run.shared.add_log_data(
                "model",
                format!("model stored by {by} in {}", path.display()),
                Some(
                    json!({"action": "store_model", "by": by, "path": path.display().to_string(),
                           "content_hash": m.content_hash()}),
                ),
            );
            // Tell the clients of the log's new entry: nothing of the run changed.
            let _ = run.shared.notify.send((run.id.clone(), run.view()));
            Ok(stored_json(&path, &m))
        })
        .await?;
        Ok(json!({ "model": model }))
    }

    pub(super) async fn random_model_load(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let run = self.controlled_run(conn).await?;
        if let Some(e) = not_now(&run.view()) {
            return Err(e);
        }
        let by = self.sender(conn).await;
        let front = self.in_front(&run).await;
        let request = LoadRequest::parse(params, &front.cfg.article, &by)?;
        let loaded = off_thread(move || {
            let test = front.test(&request.stated)?;
            Loaded::open(request, test).map(Arc::new)
        })
        .await?;
        let model = run
            .ask(|reply| Cmd::LoadModel { loaded, reply }, RUN_WAIT)
            .await?;
        Ok(json!({ "model": model }))
    }

    /// Open to every connection; nothing is kept and nothing is sent to other clients.
    pub(super) async fn random_model_preview(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let by = self.sender(conn).await;
        let run = self.inner.lock().await.random.clone();
        let front = match run {
            Some(run) => Ok((self.in_front(&run).await, not_now(&run.view()))),
            None => Err(refused(
                "not_configured",
                "Random is not configured; configure a test first.",
            )),
        };
        let params = params.clone();
        let preview = off_thread(move || rmodel::preview(&params, &by, front)).await?;
        Ok(json!({ "preview": preview }))
    }

    /// Answers once the burst has begun, so a stop from the same client is never
    /// behind it; the reading comes as a `random.model` event and in the state.
    pub(super) async fn random_model_check(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        refuse_refresh(params)?;
        let run = self.controlled_run(conn).await?;
        let by = self.sender(conn).await;
        run.ask(|reply| Cmd::CheckModel { by, reply }, RUN_WAIT)
            .await?;
        Ok(view::state_json(Some(&run.view())))
    }

    pub(super) async fn random_model_acknowledge(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let reason = text(
            params,
            "reason",
            "Going on with a changed model needs your reason in words.",
        )?;
        let run = self.controlled_run(conn).await?;
        let by = self.sender(conn).await;
        run.ask(
            |reply| Cmd::AcknowledgeModel { reason, by, reply },
            RUN_WAIT,
        )
        .await?;
        Ok(view::state_json(Some(&run.view())))
    }
}
