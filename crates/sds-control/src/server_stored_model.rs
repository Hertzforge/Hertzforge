//! A stored model in a single-shaker module (schema/PROTOCOL.md, "Random Stored
//! Models"): stored from a run's own identification, looked at, given to a run before
//! it is armed, checked, and gone on with by a person. One set of handlers for every
//! module whose run is a [`ModelSlot`].

use super::{Conn, Inner, Service};
use crate::mimo::holds::{channels_of, Holds};
use crate::mimo::model::{
    by_age, full_path, open_hold_json, refuse_refresh, station_of, stored_json, LoadRequest,
    Stated, LOAD_PARAMS, PREVIEW_PARAMS,
};
use crate::protocol::{self, ErrorCode, MethodError};
use crate::stored_model::{
    self, refused, InFront, Loaded, ModelCmd, ModelSlot, Signed, LOAD_NOT_NOW,
};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::oneshot;

/// How long a request may wait for the run thread: behind a segment of the burst or a
/// control loop, or behind the gate an acknowledged model goes through.
const RUN_WAIT: Duration = Duration::from_secs(60);

/// How long configuring a run waits for the ledgers of the models used on its channels.
const HOLDS_WAIT: Duration = Duration::from_secs(5);

/// What the log of a run says of a hold it did not raise.
pub(super) fn hold_words(h: &Value) -> String {
    let text = |k: &str| h[k].as_str().unwrap_or("not stated");
    format!(
        "an earlier check of a stored model on this setup held its run {} and no person has \
         answered it: {} (the model in {})",
        text("run_uid"),
        text("why"),
        text("folder")
    )
}

/// The channels a one-drive test uses: its controls and drives, as every module takes them
/// from the channel table.
pub(crate) fn setup_channels(
    kind: &str,
    devices: Vec<String>,
    table: &ChannelTable,
) -> Vec<String> {
    let used = (table.channels.iter())
        .filter(|c| c.enabled && matches!(c.role, ChannelRole::Control | ChannelRole::Drive));
    let used: Vec<u32> = used.map(|c| c.index).collect();
    channels_of(kind, devices, used, table)
}

/// The modules whose verbs these are.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(super) enum Module {
    Random,
    Mixed,
    Twr,
}

fn text(params: &Map<String, Value>, key: &str, words: &str) -> Result<String, MethodError> {
    protocol::named_str(params, key)?
        .map(str::trim)
        .filter(|p| !p.is_empty())
        .map(str::to_owned)
        .ok_or_else(|| MethodError::bad_params(key, words))
}

/// Whether `name` can be read as a person's name: it has a letter or a digit, and nothing that
/// does not show or that turns the order of what does.
fn is_a_name(name: &str) -> bool {
    let hidden = |c: char| {
        c.is_control()
            || matches!(c, '\u{200b}' | '\u{2060}'..='\u{2064}' | '\u{feff}' | '\u{ad}'
                | '\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}'
                | '\u{200e}' | '\u{200f}' | '\u{61c}'
                | '\u{115f}' | '\u{1160}' | '\u{3164}' | '\u{ffa0}')
    };
    name.chars().any(char::is_alphanumeric) && !name.chars().any(hidden)
}

/// The person who gives their word: the name they typed for it (`operator`), beside the name of
/// their `seat`, which does not do alone.
pub(super) fn signed(params: &Map<String, Value>, seat: String) -> Result<Signed, MethodError> {
    let name = protocol::named_str(params, "operator")?.map(str::trim);
    match name {
        Some(name) if name.chars().count() > 200 => Err(MethodError::bad_params(
            "operator",
            "A name is at most 200 characters.",
        )),
        Some(name) if is_a_name(name) => Ok(Signed::now(name, seat)),
        _ => Err(refused(
            "no_name",
            "Say who you are: type your own name, in letters that can be read. The seat's name \
             does not do.",
        )),
    }
}

async fn off_thread<T: Send + 'static>(
    f: impl FnOnce() -> Result<T, MethodError> + Send + 'static,
) -> Result<T, MethodError> {
    tokio::task::spawn_blocking(f)
        .await
        .map_err(|e| MethodError::internal(format!("the model task failed: {e}")))?
}

/// Why no model can be loaded onto this run now.
fn not_now(run: &dyn ModelSlot) -> Option<MethodError> {
    (!run.may_load()).then(|| run.wrong_state(LOAD_NOT_NOW))
}

/// Ask the run's thread and wait for its answer.
async fn ask<T>(
    run: &dyn ModelSlot,
    make: impl FnOnce(oneshot::Sender<Result<T, MethodError>>) -> ModelCmd,
) -> Result<T, MethodError> {
    let (tx, rx) = oneshot::channel();
    run.send_model(make(tx))?;
    match tokio::time::timeout(RUN_WAIT, rx).await {
        Ok(Ok(r)) => r,
        Ok(Err(_)) => Err(MethodError::internal(format!(
            "run {} ended before it answered",
            run.id()
        ))),
        Err(_) => Err(MethodError::new(
            ErrorCode::Internal,
            format!(
                "run {} did not answer within {:.0} s; the request stands",
                run.id(),
                RUN_WAIT.as_secs_f64()
            ),
        )),
    }
}

impl Service {
    /// Count a method that could drive the station, so that no check made before it is
    /// taken for a run after it. Arming a single-shaker run, starting one that waits for
    /// a check and the check itself drive nothing the run does not count.
    pub(super) async fn note_drive(&self, method: &str) {
        let (module, verb) = method.split_once('.').unwrap_or((method, ""));
        let module = match module {
            "random" => Some(Module::Random),
            "mixed" => Some(Module::Mixed),
            "twr" => Some(Module::Twr),
            _ => None,
        };
        let quiet = match (module, verb) {
            (Some(_), "arm" | "model.check" | "model.acknowledge") => true,
            (Some(module), "start") => {
                let run = self.model_slot(module).await.ok();
                let model = run.and_then(|r| r.model());
                model.is_some_and(|m| m["held"] == true)
            }
            _ => false,
        };
        if !quiet {
            self.model_checks.drove();
        }
    }

    /// One of a module's five verbs, by its last word.
    pub(super) async fn model_verb(
        &self,
        conn: &Conn,
        module: Module,
        method: &str,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let only = |keys| MethodError::only_params(params, keys);
        match method.rsplit('.').next() {
            Some("store") => {
                only(&["path", "identity"])?;
                self.model_store(conn, module, params).await
            }
            Some("load") => {
                only(LOAD_PARAMS)?;
                self.model_load(conn, module, params).await
            }
            Some("preview") => {
                only(PREVIEW_PARAMS)?;
                self.model_preview(conn, module, params).await
            }
            Some("check") => {
                only(&["refresh", "recent"])?;
                self.model_check(conn, module, params).await
            }
            Some("acknowledge") => {
                only(&["reason", "operator"])?;
                self.model_acknowledge(conn, module, params).await
            }
            _ => Err(MethodError::internal(format!("{method} has no handler"))),
        }
    }

    /// The data of a run's stored-model event, when the model is not the one last sent as
    /// `topic`.
    pub(super) fn model_to_tell(
        &self,
        inner: &mut Inner,
        topic: &'static str,
        run_id: &str,
        model: Option<&Arc<Value>>,
    ) -> Option<Value> {
        let model = model?;
        let last = inner.models_sent.get(topic);
        if last.is_some_and(|(id, was)| id == run_id && was == model) {
            return None;
        }
        (inner.models_sent).insert(topic, (run_id.to_owned(), model.clone()));
        Some(json!({"run_id": run_id, "model": **model}))
    }

    async fn model_slot(&self, module: Module) -> Result<Arc<dyn ModelSlot>, MethodError> {
        let inner = self.inner.lock().await;
        match module {
            Module::Random => inner.need_run().map(|r| r as Arc<dyn ModelSlot>),
            Module::Mixed => (inner.mixed.clone())
                .map(|r| r as Arc<dyn ModelSlot>)
                .ok_or_else(super::mixed_methods::not_configured),
            Module::Twr => (inner.twr.clone())
                .map(|r| r as Arc<dyn ModelSlot>)
                .ok_or_else(super::twr_methods::not_configured),
        }
    }

    async fn controlled_slot(
        &self,
        conn: &Conn,
        module: Module,
    ) -> Result<Arc<dyn ModelSlot>, MethodError> {
        self.inner
            .lock()
            .await
            .session
            .require_controller(conn.id)?;
        self.model_slot(module).await
    }

    /// The run's setup, and the channel table and the station as they stand.
    async fn in_front(&self, run: &dyn ModelSlot) -> InFront {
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
            run_id: run.id().to_owned(),
            setup: run.setup(),
            table: inner.table.table.clone(),
            table_changed: *run.table() != inner.table.table,
            structure: inner.stations.single_drive_structure(),
            station: station_of(&json!({"kind": selection.kind(), "devices": devices,
                "experimental": hertzforge_station::is_experimental(class)})),
        }
    }

    /// The holds that no person has answered on the channels in front, the oldest first, for
    /// the state and the log of a run that is being configured. A disk that does not answer
    /// is passed over: a run that takes a model asks again.
    pub(super) async fn setup_holds(&self) -> Vec<Value> {
        let place = self.setup_place().await;
        let read = off_thread(move || {
            let open = by_age(place.met(None).open);
            Ok(open.iter().map(open_hold_json).collect())
        });
        match tokio::time::timeout(HOLDS_WAIT, read).await {
            Ok(Ok(open)) => open,
            _ => Vec::new(),
        }
    }

    /// Whether a test may be armed to drive the setup in front: its channel table is applied,
    /// and no hold raised on its channels is waiting to be written ([`Holds::may_drive`]).
    pub(super) fn drive_gate(&self, inner: &super::Inner) -> Result<(), MethodError> {
        inner.table.arm_gate()?;
        let table = &inner.table.table;
        let used = || table.channels.iter().filter(|c| c.enabled);
        if !used().any(|c| c.role == ChannelRole::Drive) {
            return Ok(());
        }
        let selection = inner.stations.selected();
        let used = used().map(|c| c.index);
        let channels = channels_of(selection.kind(), selection.devices(), used, table);
        Holds::on(&self.opts.data_root, channels).may_drive()
    }

    /// The service's register of holds, for the setup in front.
    async fn setup_place(&self) -> Holds {
        let inner = self.inner.lock().await;
        let selection = inner.stations.selected();
        let channels = setup_channels(selection.kind(), selection.devices(), &inner.table.table);
        Holds::on(&self.opts.data_root, channels)
    }

    async fn model_store(
        &self,
        conn: &Conn,
        module: Module,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let path = PathBuf::from(text(
            params,
            "path",
            "Name the model's folder with \"path\".",
        )?);
        full_path(&path)?;
        let run = self.controlled_slot(conn, module).await?;
        let Some(own) = run.own() else {
            let held = run.model().is_some_and(|m| m["held"] == true);
            return Err(if held {
                refused(
                    "model_held",
                    "This run holds a stored model and measured no identification of its own, so \
                     there is nothing new to save.",
                )
            } else {
                run.wrong_state(
                    "Storing a model (no identification has been measured in this run yet)",
                )
            });
        };
        let by = self.sender(conn).await;
        let stated = Stated::parse(params, own.setup.article())?;
        let (stored, root) = {
            let inner = self.inner.lock().await;
            (inner.stored.clone(), self.opts.data_root.clone())
        };
        let (model, measured) = off_thread(move || {
            let m = stored_model::store(&path, &own, &stated, None)?;
            run.log().line(
                "model",
                format!("model stored by {by} in {}", path.display()),
                Some(
                    json!({"action": "store_model", "by": by, "path": path.display().to_string(),
                           "content_hash": m.content_hash()}),
                ),
            );
            run.tell();
            let measured = Holds::of(&root, &m, Vec::new());
            let same = stored
                .iter()
                .filter(|(h, p)| h.same_measurement(&measured) && p.is_dir());
            let before: Vec<PathBuf> = same.map(|(_, p)| p.clone()).collect();
            Ok((stored_json(&path, &m, &before), (measured, path)))
        })
        .await?;
        self.inner.lock().await.stored.push(measured);
        Ok(json!({ "model": model }))
    }

    async fn model_load(
        &self,
        conn: &Conn,
        module: Module,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let run = self.controlled_slot(conn, module).await?;
        if let Some(e) = not_now(&*run) {
            return Err(e);
        }
        let by = self.sender(conn).await;
        let front = self.in_front(&*run).await;
        let given = |key: &str| params.get(key).is_some_and(|v| !v.is_null());
        let mode = given("mode");
        let mut params = params.clone();
        if !mode {
            params.insert("mode".into(), "compare".into());
        }
        // Whoever declares the setup untouched answers for the checks that follow, and for a
        // refresh that one of them stores.
        let by = if given("untouched") {
            signed(&params, by)?.to_string()
        } else {
            by
        };
        params.remove("operator");
        let mut request = LoadRequest::parse(&params, front.setup.article(), &by)?;
        let place = self.setup_place().await;
        let loaded = off_thread(move || {
            let test = front.test(&request.stated)?;
            if !mode {
                request.mode = test.default_mode();
            }
            Loaded::open(request, test, &place).map(Arc::new)
        })
        .await?;
        let model = ask(&*run, |reply| ModelCmd::Load {
            loaded,
            desk: self.model_checks.clone(),
            reply,
        })
        .await?;
        Ok(json!({ "model": model }))
    }

    /// Open to every connection; nothing is kept and nothing is sent to other clients.
    async fn model_preview(
        &self,
        conn: &Conn,
        module: Module,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let by = self.sender(conn).await;
        let front = match self.model_slot(module).await {
            Ok(run) => Ok((self.in_front(&*run).await, not_now(&*run))),
            Err(e) => Err(e),
        };
        let place = self.setup_place().await;
        let params = params.clone();
        let preview =
            off_thread(move || stored_model::preview(&params, &by, &place, front)).await?;
        Ok(json!({ "preview": preview }))
    }

    /// Answers once the burst has begun, so a stop from the same client is never
    /// behind it; the reading comes as a `<module>.model` event and in the state.
    async fn model_check(
        &self,
        conn: &Conn,
        module: Module,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        refuse_refresh(params)?;
        let recent = protocol::param_bool(params, "recent")?.unwrap_or(false);
        let run = self.controlled_slot(conn, module).await?;
        let by = self.sender(conn).await;
        ask(&*run, |reply| ModelCmd::Check { by, recent, reply }).await?;
        Ok(run.state_json())
    }

    async fn model_acknowledge(
        &self,
        conn: &Conn,
        module: Module,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let reason = text(
            params,
            "reason",
            "Going on with a changed model needs your reason in words.",
        )?;
        let run = self.controlled_slot(conn, module).await?;
        let by = signed(params, self.sender(conn).await)?;
        ask(&*run, |reply| ModelCmd::Acknowledge { reason, by, reply }).await?;
        Ok(run.state_json())
    }
}
