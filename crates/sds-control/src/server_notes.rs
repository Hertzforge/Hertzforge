//! An agent client's notes (schema/PROTOCOL.md, "Agent Notes"): `run.note` writes
//! an entry of its own kind, `agent_note`, to the log of a live run, or to the
//! log of a module's last run folder once its record has closed. Only an agent
//! client writes one, at any level, holding the seat or not; the controller never
//! does, and the run report never counts one as an operator's or the controller's
//! event. Only the time (the station's), the action and the actor (the agent
//! client, as the service names it) are required; whatever else the agent keeps
//! (`text`, `fields`) is optional, and an empty member never holds up a test.

use super::seat_methods::{agent_name, agent_note_live, AGENT_NOTE};
use super::{Conn, Service};
use crate::protocol::{ErrorCode, MethodError};
use serde_json::{json, Map, Value};
use std::io::Write;
use std::sync::Arc;

fn refused(reason: &'static str, message: String, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

/// One note at a time is appended to a closed folder's log.
static FOLDER_NOTES: std::sync::Mutex<()> = std::sync::Mutex::new(());

/// Append `entry` (its `seq` the log's next) to the closed run folder's log.
fn append_to_folder(
    folder: &std::path::Path,
    mut entry: Map<String, Value>,
) -> Result<u64, String> {
    let _one = FOLDER_NOTES.lock();
    let path = folder.join("log.jsonl");
    let text = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
    let seq = text
        .lines()
        .filter_map(|l| serde_json::from_str::<Value>(l).ok())
        .filter_map(|v| v["seq"].as_u64())
        .max()
        .map_or(0, |s| s + 1);
    entry.insert("seq".into(), json!(seq));
    let mut line = serde_json::to_vec(&Value::Object(entry)).map_err(|e| e.to_string())?;
    line.push(b'\n');
    let mut f = std::fs::OpenOptions::new()
        .append(true)
        .open(&path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    // A log cut short by a stop that killed the service ends without a newline.
    if !text.is_empty() && !text.ends_with('\n') {
        line.insert(0, b'\n');
    }
    f.write_all(&line)
        .and_then(|_| f.sync_data())
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(seq)
}

impl Service {
    /// `run.note {action, text?, fields?, module?}`.
    pub(super) async fn run_note(
        self: &Arc<Self>,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let Some(client) = &conn.agent else {
            return Err(refused(
                "agent_only",
                "run.note is an agent client's note; a person's goes in the run log as theirs."
                    .into(),
                json!({}),
            ));
        };
        let action = params
            .get("action")
            .and_then(Value::as_str)
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| {
                MethodError::bad_params("action", "the note's action, a non-empty string")
            })?;
        let text = params
            .get("text")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty());
        let fields = match params.get("fields") {
            None | Some(Value::Null) => Map::new(),
            Some(Value::Object(m)) => m.clone(),
            Some(_) => return Err(MethodError::bad_params("fields", "an object")),
        };
        let module = params.get("module").and_then(Value::as_str);
        let actor = agent_name(client);
        let at_unix = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64());
        let mut data = fields;
        data.insert("time".into(), json!(at_unix));
        data.insert("action".into(), json!(action));
        data.insert("actor".into(), json!(actor));
        data.insert("by".into(), json!(actor));
        if let Some(t) = text {
            data.insert("text".into(), json!(t));
        }
        let words = format!("{actor}: {}", text.unwrap_or(action));
        let data = Value::Object(data);
        let wrote = {
            let inner = self.inner.lock().await;
            agent_note_live(&inner, module, &words, &data)
        };
        let answer = |to: &str, modules: Vec<&str>, folder: Option<String>, seq: Option<u64>| {
            json!({"kind": AGENT_NOTE, "at_unix": at_unix, "action": action, "actor": actor,
                   "to": to, "modules": modules, "folder": folder, "seq": seq})
        };
        if !wrote.is_empty() {
            return Ok(answer("live", wrote, None, None));
        }
        let Some(module) = module else {
            return Err(refused(
                "no_live_run",
                "No run is live; name the module whose last run folder takes the note.".into(),
                json!({}),
            ));
        };
        let mut q = Map::new();
        q.insert("module".into(), json!(module));
        let out = self.run_outcome(conn, &q).await?;
        let Some(folder) = out["folder"].as_str().map(str::to_owned) else {
            return Err(refused(
                "no_run_folder",
                format!("{module} has no run folder to take the note."),
                json!({"module": module}),
            ));
        };
        if out["complete"] != true {
            return Err(refused(
                "record_open",
                format!(
                    "{module}'s run record is still being closed; the note goes in once it \
                     has (try again)."
                ),
                json!({"module": module, "folder": folder}),
            ));
        }
        let mut entry = Map::new();
        entry.insert("at_unix".into(), json!(at_unix));
        entry.insert("frame".into(), Value::Null);
        entry.insert("kind".into(), json!(AGENT_NOTE));
        entry.insert("text".into(), json!(words));
        entry.insert("data".into(), data);
        let seq = append_to_folder(std::path::Path::new(&folder), entry)
            .map_err(|e| MethodError::internal(format!("The note could not be written: {e}")))?;
        Ok(answer("folder", vec![module], Some(folder), Some(seq)))
    }
}
