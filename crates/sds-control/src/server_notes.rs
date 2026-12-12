//! An agent client's notes (schema/PROTOCOL.md, "Agent Notes"): `run.note` writes
//! an entry of its own kind, `agent_note`, to the log of a live run, or to the
//! log of a module's last run folder once its record has closed. Only an agent
//! client writes one, at any level, and only to a run it took part in: one it held
//! the seat for at some time while the run was live (a run under its hand-off is
//! one). The service keeps which agents took part in each module's live run and
//! last run (in memory: after a restart, an earlier run takes no note). A note's
//! data is at most `NOTE_MAX_BYTES`, and a run takes at most `NOTES_PER_RUN`. The
//! controller never writes one, and the run report never counts one as an
//! operator's or the controller's event. Only the time (the station's), the action and the actor (the agent
//! client, as the service names it) are required; whatever else the agent keeps
//! (`text`, `fields`) is optional, and an empty member never holds up a test.

use super::seat_methods::{agent_name, agent_note_live, live_modules, AGENT_NOTE};
use super::{Conn, Inner, Service};
use crate::protocol::{ErrorCode, MethodError};
use serde_json::{json, Map, Value};
use std::collections::{BTreeSet, HashMap};
use std::io::{Read, Seek, SeekFrom, Write};
use std::sync::Arc;

/// The most bytes a note's data (its JSON, fields and text with the service's
/// members) may take: `note_too_large` past it.
pub const NOTE_MAX_BYTES: usize = 8192;

/// The most notes one run takes, live and in its folder together: `note_limit`
/// past it.
pub const NOTES_PER_RUN: u32 = 200;

/// How much of a closed folder's log is read, from its end, for the next `seq`.
const TAIL_BYTES: u64 = 64 * 1024;

/// One run as the notes see it: the agents that took part (by certificate
/// fingerprint), the notes it took, and the folder its first folder note went to.
#[derive(Debug, Default)]
struct RunPart {
    agents: BTreeSet<String>,
    notes: u32,
    folder: Option<String>,
}

/// Which agent clients took part in each module's run: the one live now and the
/// last one that ended. Kept up on each orphan-clock tick and seat change.
#[derive(Debug, Default)]
pub struct NoteLedger {
    live: HashMap<&'static str, RunPart>,
    last: HashMap<&'static str, RunPart>,
}

impl NoteLedger {
    /// The runs live now, and the agent holding the seat (if one does): it takes
    /// part in each. A run no longer live becomes its module's last.
    fn tick(&mut self, live: &[&'static str], holder: Option<&str>) {
        for m in live {
            let run = self.live.entry(m).or_default();
            if let Some(h) = holder {
                run.agents.insert(h.to_owned());
            }
        }
        let ended: Vec<&'static str> = self
            .live
            .keys()
            .copied()
            .filter(|m| !live.contains(m))
            .collect();
        for m in ended {
            if let Some(run) = self.live.remove(m) {
                self.last.insert(m, run);
            }
        }
    }
}

fn not_participant(module: &str, message: String) -> MethodError {
    refused("not_participant", message, json!({"module": module}))
}

fn note_limit(module: &str) -> MethodError {
    refused(
        "note_limit",
        format!("{module}'s run has taken its {NOTES_PER_RUN} notes."),
        json!({"module": module, "limit": NOTES_PER_RUN}),
    )
}

fn refused(reason: &'static str, message: String, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

/// One note at a time is appended to a closed folder's log.
static FOLDER_NOTES: std::sync::Mutex<()> = std::sync::Mutex::new(());

/// The log's next `seq`, read from its last `TAIL_BYTES` (a log's `seq` rises
/// line by line), and whether it ends without a newline.
fn tail_seq(f: &mut std::fs::File) -> std::io::Result<(u64, bool)> {
    let len = f.metadata()?.len();
    let from = len.saturating_sub(TAIL_BYTES);
    f.seek(SeekFrom::Start(from))?;
    let mut tail = Vec::new();
    f.read_to_end(&mut tail)?;
    let cut = !tail.is_empty() && !tail.ends_with(b"\n");
    let mut lines: Vec<&[u8]> = tail.split(|b| *b == b'\n').collect();
    if from > 0 && !lines.is_empty() {
        // The first piece may be part of a line.
        lines.remove(0);
    }
    let seq = lines
        .iter()
        .rev()
        .filter_map(|l| serde_json::from_slice::<Value>(l).ok())
        .find_map(|v| v["seq"].as_u64());
    match seq {
        Some(s) => Ok((s + 1, cut)),
        None if len == 0 => Ok((0, false)),
        None => Err(std::io::Error::other(
            "no entry with a seq in the log's last 64 KiB",
        )),
    }
}

/// Append `entry` (its `seq` the log's next) to the closed run folder's log.
pub(super) fn append_to_folder(
    folder: &std::path::Path,
    mut entry: Map<String, Value>,
) -> Result<u64, String> {
    let _one = FOLDER_NOTES.lock();
    let path = folder.join("log.jsonl");
    let mut f = std::fs::OpenOptions::new()
        .read(true)
        .append(true)
        .open(&path)
        .map_err(|e| format!("{}: {e}", path.display()))?;
    let (seq, cut) = tail_seq(&mut f).map_err(|e| format!("{}: {e}", path.display()))?;
    entry.insert("seq".into(), json!(seq));
    let mut line = serde_json::to_vec(&Value::Object(entry)).map_err(|e| e.to_string())?;
    line.push(b'\n');
    // A log cut short by a stop that killed the service ends without a newline.
    if cut {
        line.insert(0, b'\n');
    }
    f.write_all(&line)
        .and_then(|_| f.sync_data())
        .map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(seq)
}

impl Service {
    /// Keep the note ledger up: the runs live now, and the agent holding the seat.
    pub(super) fn notes_tick(&self, inner: &Inner) {
        let live = live_modules(inner);
        let holder = inner
            .session
            .agent_seat()
            .map(|a| a.client.fingerprint.clone());
        let mut l = match self.notes.lock() {
            Ok(l) => l,
            Err(l) => l.into_inner(),
        };
        l.tick(&live, holder.as_deref());
    }

    fn ledger(&self) -> std::sync::MutexGuard<'_, NoteLedger> {
        match self.notes.lock() {
            Ok(l) => l,
            Err(l) => l.into_inner(),
        }
    }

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
        let size = serde_json::to_vec(&data).map_or(usize::MAX, |b| b.len()) + words.len();
        if size > NOTE_MAX_BYTES {
            return Err(refused(
                "note_too_large",
                format!("A note takes at most {NOTE_MAX_BYTES} bytes; this one is {size}."),
                json!({"bytes": size, "limit": NOTE_MAX_BYTES}),
            ));
        }
        let me = client.fingerprint.as_str();
        let wrote = {
            let inner = self.inner.lock().await;
            self.notes_tick(&inner);
            let mut ledger = self.ledger();
            let live: Vec<&'static str> = live_modules(&inner)
                .into_iter()
                .filter(|m| module.is_none_or(|x| x == *m))
                .collect();
            let part: Vec<&'static str> = live
                .iter()
                .copied()
                .filter(|m| ledger.live.get(m).is_some_and(|r| r.agents.contains(me)))
                .collect();
            if let Some(m) = live.first().filter(|_| part.is_empty()) {
                return Err(not_participant(
                    m,
                    format!(
                        "{actor} has not held the seat during {m}'s run, so it takes no note \
                         of {actor}'s."
                    ),
                ));
            }
            if let Some(m) = part.iter().find(|m| {
                ledger
                    .live
                    .get(*m)
                    .is_some_and(|r| r.notes >= NOTES_PER_RUN)
            }) {
                return Err(note_limit(m));
            }
            let wrote = agent_note_live(&inner, module, &|m| part.contains(&m), &words, &data);
            for m in &wrote {
                if let Some(r) = ledger.live.get_mut(m) {
                    r.notes += 1;
                }
            }
            wrote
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
        // The module's last run, as the ledger saw it: the agent took part, and its
        // folder is this one (the first folder note binds it).
        let module: &'static str = {
            let mut ledger = self.ledger();
            let Some((&m, run)) = ledger.last.iter_mut().find(|(m, _)| **m == module) else {
                return Err(not_participant(
                    module,
                    format!(
                        "The service has not seen {module}'s last run live (it may have run \
                         before the service started), so it takes no agent's note."
                    ),
                ));
            };
            if !run.agents.contains(me) {
                return Err(not_participant(
                    m,
                    format!(
                        "{actor} did not hold the seat during {m}'s last run, so it takes no \
                         note of {actor}'s."
                    ),
                ));
            }
            if run.folder.as_ref().is_some_and(|f| *f != folder) {
                return Err(not_participant(
                    m,
                    format!(
                        "{m}'s last folder is not of the run {actor} took part in, so it \
                         takes no note of {actor}'s."
                    ),
                ));
            }
            if run.notes >= NOTES_PER_RUN {
                return Err(note_limit(m));
            }
            run.folder = Some(folder.clone());
            run.notes += 1;
            m
        };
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
