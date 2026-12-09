//! The agent seat's side of the service (docs/agent-seat.md): agent connections,
//! dropped when the station's seat setting no longer admits them; the site's
//! ceiling as a plain value; and the `seat.setting` event. The setting itself is
//! never changed here: no method of the service writes it.

use super::{connection, Service};
use crate::agent_client::AgentClient;
use crate::protocol::{ErrorCode, MethodError};
use crate::seat_setting::SeatSummary;
use serde_json::{Map, Value};
use std::sync::Arc;
use tokio::sync::watch;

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
    /// station's key, or writes there, whatever file it takes.
    pub(super) fn refuse_seat_paths(&self, params: &Map<String, Value>) -> Result<(), MethodError> {
        let Some(live) = self.opts.record.seat.as_ref() else {
            return Ok(());
        };
        fn names(live: &crate::seat_setting::SeatLive, v: &Value) -> bool {
            match v {
                Value::String(s) => live.guards(s),
                Value::Array(a) => a.iter().any(|v| names(live, v)),
                Value::Object(o) => o.values().any(|v| names(live, v)),
                _ => false,
            }
        }
        if params.values().any(|v| names(live, v)) {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "seat_folder",
                "That path is in the station's seat setting folder, which no method reads or \
                 writes.",
            ));
        }
        Ok(())
    }

    /// Say a change of the seat setting to every connection (`seat.setting`).
    pub(crate) fn seat_changed(&self, summary: &SeatSummary) {
        let mut data = summary.facts();
        data["text"] = summary.words().into();
        self.emit("seat.setting", data);
    }
}
