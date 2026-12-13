//! The agent seat's side of the service (docs/agent-seat.md): agent connections,
//! dropped when the station's seat setting no longer admits them; the site's
//! ceiling as a plain value; and the `seat.setting` event. The setting itself is
//! never changed here: no method of the service writes it.

use super::{connection, Service};
use crate::agent_client::AgentClient;
use crate::protocol::{ErrorCode, MethodError};
use crate::seat_setting::SeatSummary;
use serde_json::{json, Map, Value};
use std::sync::Arc;
use std::time::Duration;
use tokio::sync::watch;

/// How long the seat-folder check of one call's paths may take before the call is
/// refused ([`Service::refuse_seat_paths`]).
pub const GUARD_WAIT: Duration = Duration::from_secs(5);

/// How many seat-folder checks may run on the blocking pool at once.
pub const GUARD_CHECKS: usize = 8;

static GUARD_SLOTS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(GUARD_CHECKS);

/// What the seat-folder check of a call's paths found.
#[derive(Debug, PartialEq, Eq)]
enum Guarded {
    Clear,
    Reaches,
    /// Not checked in time, or the check failed: refused as if it reached.
    Unchecked,
}

/// The answer of the check `task` (true: a path reaches the folder), or
/// [`Guarded::Unchecked`] when it does not come within `wait` or the task fails.
async fn guard_within(
    wait: Duration,
    task: impl std::future::Future<Output = Result<bool, tokio::task::JoinError>>,
) -> Guarded {
    match tokio::time::timeout(wait, task).await {
        Ok(Ok(false)) => Guarded::Clear,
        Ok(Ok(true)) => Guarded::Reaches,
        Ok(Err(_)) | Err(_) => Guarded::Unchecked,
    }
}

/// Run the check `check` on the blocking pool under one of `slots`, within `wait`
/// in all (the wait for a slot included). The slot is held until the check's
/// blocking work really ends, so a file system that hangs ties up at most as many
/// of the pool's threads as there are slots, never all of them; a check that finds
/// no slot in time is [`Guarded::Unchecked`].
async fn guard_limited(
    slots: &'static tokio::sync::Semaphore,
    wait: Duration,
    check: impl FnOnce() -> bool + Send + 'static,
) -> Guarded {
    let deadline = tokio::time::Instant::now() + wait;
    let Ok(Ok(slot)) = tokio::time::timeout_at(deadline, slots.acquire()).await else {
        return Guarded::Unchecked;
    };
    let task = tokio::task::spawn_blocking(move || {
        let _slot = slot;
        check()
    });
    guard_within(
        deadline.saturating_duration_since(tokio::time::Instant::now()),
        task,
    )
    .await
}

/// Ends when the seat setting no longer admits the connection's agent client `agent`
/// (the seat off, the client removed or reinstalled under another name or ceiling),
/// or when nothing watches the setting any more; never, on a person's connection or
/// on one no setting is watched for.
pub(super) async fn dropped_by_seat(
    agent: Option<&AgentClient>,
    seat: &mut Option<watch::Receiver<Arc<SeatSummary>>>,
) {
    let (Some(agent), Some(seat)) = (agent, seat.as_mut()) else {
        return std::future::pending().await;
    };
    loop {
        if !crate::agent_seat::admits(&seat.borrow_and_update(), agent) {
            return;
        }
        if seat.changed().await.is_err() {
            return;
        }
    }
}

/// Serve one agent client's connection: the same `sds/1` as a person's, on a stream
/// the agent listener has already secured, with the client it matched.
pub async fn agent_connection<S>(
    stream: S,
    peer: String,
    agent: AgentClient,
    seat: watch::Receiver<Arc<SeatSummary>>,
    service: Arc<Service>,
) -> Result<(), Box<tokio_tungstenite::tungstenite::Error>>
where
    S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin + Send + 'static,
{
    if !crate::agent_seat::admits(&seat.borrow(), &agent) {
        return Ok(());
    }
    connection(stream, peer, service, Some(agent), Some(seat)).await
}

impl Service {
    /// The seat setting as the service last read it (off when it watches none).
    pub fn seat_summary(&self) -> SeatSummary {
        self.opts
            .record
            .seat
            .as_ref()
            .map(|s| s.get())
            .unwrap_or_default()
    }

    /// Refuse a request any of whose parameters names a path in the seat setting's
    /// folder (`seat_folder`): no method reads the setting, its audit file or the
    /// station's key, or writes there, whatever file it takes. A stop or abort
    /// ([`super::PATHLESS_METHODS`]) is not looked at; of the rest, only strings
    /// that could name a file ([`crate::seat_setting::looks_like_a_path`]), and
    /// those on a blocking thread: a call whose paths are not checked within
    /// [`GUARD_WAIT`] (a file system that hangs) is refused.
    pub(super) async fn refuse_seat_paths(
        &self,
        method: &str,
        params: &Map<String, Value>,
    ) -> Result<(), MethodError> {
        let Some(live) = self.opts.record.seat.as_ref() else {
            return Ok(());
        };
        if super::PATHLESS_METHODS.contains(&method) {
            return Ok(());
        }
        fn texts(v: &Value, out: &mut Vec<String>) {
            match v {
                Value::String(s) if crate::seat_setting::looks_like_a_path(s) => {
                    out.push(s.clone())
                }
                Value::Array(a) => a.iter().for_each(|v| texts(v, out)),
                Value::Object(o) => o.values().for_each(|v| texts(v, out)),
                _ => {}
            }
        }
        let mut found = Vec::new();
        params.values().for_each(|v| texts(v, &mut found));
        if found.is_empty() {
            return Ok(());
        }
        let live = live.clone();
        // The text that reached the folder, so the refusal can say which field of the
        // request it was: "that path" alone left a person nothing to change.
        let reached = Arc::new(std::sync::Mutex::new(None::<String>));
        let noted = reached.clone();
        let guarded = guard_limited(&GUARD_SLOTS, GUARD_WAIT, move || {
            let hit = found.into_iter().find(|t| live.guards(t));
            let reaches = hit.is_some();
            if let Ok(mut n) = noted.lock() {
                *n = hit;
            }
            reaches
        })
        .await;
        match guarded {
            Guarded::Clear => Ok(()),
            Guarded::Reaches => {
                let which = reached.lock().ok().and_then(|n| n.clone());
                Err(MethodError::named(
                    ErrorCode::Refused,
                    "seat_folder",
                    match which {
                        Some(t) => format!(
                            "\"{t}\" in this request names a path in the station's seat setting \
                             folder, which no method reads or writes."
                        ),
                        None => "That path is in the station's seat setting folder, which no \
                                 method reads or writes."
                            .to_owned(),
                    },
                ))
            }
            Guarded::Unchecked => Err(MethodError::named(
                ErrorCode::Refused,
                "seat_folder",
                "That path could not be checked against the station's seat setting folder in \
                 time, so it is refused.",
            )),
        }
    }

    /// The station's agent seat as `session.state` and `session.changed` carry it
    /// (`agent_seat`): whether it is on, and the site's ceiling level (0 while off).
    /// Every screen reads it to show agent controls only while the seat is on.
    /// `None` while there is no setting file: the messages are then as before the
    /// seat, byte for byte.
    pub(crate) fn agent_seat_view(&self) -> Option<Value> {
        let ceiling = self.site_ceiling_source();
        if !ceiling.present() {
            return None;
        }
        let enabled = ceiling.enabled();
        let level = if enabled { ceiling.level().number() } else { 0 };
        Some(json!({"enabled": enabled, "ceiling": level}))
    }

    /// `agent_seat` added to a `session.state` answer, when there is a setting.
    pub(super) fn with_agent_seat(&self, mut state: Value) -> Value {
        if let Some(view) = self.agent_seat_view() {
            state["agent_seat"] = view;
        }
        state
    }

    /// The members `session.changed` carries beside its usual ones: the agent
    /// holder's and the approvals' (`Session::changed_members`), and `agent_seat`
    /// when there is a setting.
    pub(super) fn seat_members(&self, inner: &super::Inner) -> Value {
        let mut members = self.with_agent_seat(json!({}));
        let holder = self.usable_level(inner, inner.session.changed_members());
        crate::session::add_members(&mut members, &holder);
        members
    }

    /// Say a change of the seat setting to every connection: `seat.setting`, and a
    /// `session.changed` with the seat's new `agent_seat`.
    pub(crate) async fn seat_changed(&self, summary: &SeatSummary) {
        let mut data = summary.facts();
        data["text"] = summary.words().into();
        self.emit("seat.setting", data);
        let inner = self.inner.lock().await;
        self.session_changed(&inner);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The check's answer when it comes in time; a refusal when it is late or its
    /// task fails.
    #[tokio::test]
    async fn a_late_or_failed_check_refuses() {
        let wait = Duration::from_millis(200);
        let quick = |v| tokio::task::spawn_blocking(move || v);
        assert_eq!(guard_within(wait, quick(false)).await, Guarded::Clear);
        assert_eq!(guard_within(wait, quick(true)).await, Guarded::Reaches);
        let slow = tokio::task::spawn_blocking(|| {
            std::thread::sleep(Duration::from_secs(2));
            false
        });
        let t0 = std::time::Instant::now();
        assert_eq!(guard_within(wait, slow).await, Guarded::Unchecked);
        assert!(t0.elapsed() < Duration::from_secs(1), "{:?}", t0.elapsed());
        let failed = tokio::task::spawn_blocking(|| -> bool { panic!("the check failed") });
        assert_eq!(guard_within(wait, failed).await, Guarded::Unchecked);
    }

    /// Checks that hang hold their slots: no more than the slots' number run at once,
    /// and one that finds no slot in time is refused without starting.
    #[tokio::test(flavor = "multi_thread", worker_threads = 2)]
    async fn hanging_checks_take_at_most_their_slots_of_the_blocking_pool() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static SLOTS: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(3);
        static RUNNING: AtomicUsize = AtomicUsize::new(0);
        static MOST: AtomicUsize = AtomicUsize::new(0);
        let (release, hold) = std::sync::mpsc::channel::<()>();
        let hold = Arc::new(std::sync::Mutex::new(hold));
        let wait = Duration::from_millis(300);
        let mut checks = Vec::new();
        for _ in 0..10 {
            let hold = hold.clone();
            checks.push(tokio::spawn(guard_limited(&SLOTS, wait, move || {
                let n = RUNNING.fetch_add(1, Ordering::SeqCst) + 1;
                MOST.fetch_max(n, Ordering::SeqCst);
                let _ = hold.lock().unwrap().recv_timeout(Duration::from_secs(5));
                RUNNING.fetch_sub(1, Ordering::SeqCst);
                false
            })));
        }
        let t0 = std::time::Instant::now();
        for c in checks {
            assert_eq!(c.await.unwrap(), Guarded::Unchecked);
        }
        assert!(t0.elapsed() < Duration::from_secs(2), "{:?}", t0.elapsed());
        assert!(
            MOST.load(Ordering::SeqCst) <= 3,
            "{} ran at once",
            MOST.load(Ordering::SeqCst)
        );
        drop(release);
    }
}
