//! Controller and observers (schema/PROTOCOL.md, "Controller and Observers").
//!
//! One connection at a time holds control; every other connection observes. This
//! module is the seat's bookkeeping and nothing else: who holds it, the lease that
//! resumes it, and the orphan clock that ends an unattended run. It never touches a
//! run itself; [`Session::expire`] says when the service must stop one. Time is
//! passed in, so every rule here is tested without waiting.

use crate::agent_client::AgentClient;
use crate::approvals::Approvals;
use crate::protocol::{ErrorCode, MethodError};
use crate::seat::{AgentSeat, Hander, Level, Scope, StopOn};
use serde_json::{json, Value};
use std::time::{Duration, Instant};

/// A connection's identity inside this process.
pub type ConnId = u64;

/// How often the service pings each connection.
pub const HEARTBEAT: Duration = Duration::from_secs(5);
/// How long a seat or an unattended run is kept for a client to claim.
pub const TIMEOUT: Duration = Duration::from_secs(30);
/// Heartbeats with nothing inbound before a connection is treated as gone.
pub const MISSED_HEARTBEATS: u32 = 3;
/// How a run log names the sender of a stop or an abort it was never told of. Every
/// stop and abort carries its sender from [`Session::client_name`], so a log that
/// reads this has lost one; it never guesses a person.
pub const UNNAMED_SENDER: &str = "a sender the run was not told of";
/// How a run log names the service when it stops a run nobody held control of.
pub const ORPHAN_BY: &str = "the service (nobody held control)";
/// How a run log names the service when it stops a run as it shuts down
/// (`Service::shutdown`). Its safe stop says so; a safe stop by anyone else is the
/// orphan clock's.
pub const SHUTDOWN_BY: &str = "the service (shutting down)";
/// How a run log names the service when it stops a run because an instrument's
/// reading crossed a limit (schema/PROTOCOL.md, "Instruments").
pub const LIMIT_BY: &str = "the service (an instrument limit)";
/// What began a safe stop sent by [`LIMIT_BY`], for a run's end and its log.
pub const LIMIT_WORDS: &str = "A station instrument crossed a limit or could not be read";
/// The senders a run log names that are no client: the service's own stops and a
/// sender the run was never told of (schema/PROTOCOL.md, "Run Log"). A report counts
/// none of them as a client's action.
pub const SERVICE_SENDERS: [&str; 4] = [ORPHAN_BY, SHUTDOWN_BY, UNNAMED_SENDER, LIMIT_BY];

/// Words a client sent with a command (an override's acknowledgement), with how the
/// run log names the client that sent them ([`Session::client_name`]).
#[derive(Clone, Debug)]
pub struct Signed {
    pub words: String,
    pub by: String,
}

struct Seat {
    /// The holding connection, or `None` while its holder is absent (dropped without
    /// a goodbye; the seat is kept for the timeout so the same lease can resume it).
    conn: Option<ConnId>,
    name: String,
    lease: String,
    /// Set while an agent client holds the seat (a person handed it off).
    agent: Option<AgentSeat>,
}

/// The result of a successful `session.claim`.
#[derive(Debug, Clone, PartialEq)]
pub struct Claimed {
    pub lease: String,
    pub resumed: bool,
}

/// What [`Session::expire`] found.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Expiry {
    /// The seat or the clock changed, so `session.changed` is due.
    pub changed: bool,
    /// A run is live and nobody holds control: end it with the controlled stop.
    pub safe_stop: bool,
}

/// The seat, its lease and the orphan clock.
pub struct Session {
    seat: Option<Seat>,
    leases: u64,
    /// The operator the last setup applied from the seat names, and that seat's lease.
    person: Option<(String, String)>,
    /// When the orphan clock runs out, if it is running.
    deadline: Option<Instant>,
    heartbeat: Duration,
    timeout: Duration,
    /// The agent's requests, the people's approvals and Gate 2.
    pub approvals: Approvals,
    /// Connections the service has seen close: no seat is handed to one.
    gone: std::collections::HashSet<ConnId>,
}

tokio::task_local! {
    static CARRIES_OUT: ConnId;
}

/// Carry out `f`, an act an agent proposed and the person on `conn` approved: the agent keeps
/// the seat, and the act is the person's.
pub async fn carrying_out<F: std::future::Future>(conn: ConnId, f: F) -> F::Output {
    CARRIES_OUT.scope(conn, f).await
}

/// Whether the call being carried out is an act the person on `conn` approved.
pub fn carries_out(conn: ConnId) -> bool {
    CARRIES_OUT.try_with(|c| *c == conn).unwrap_or(false)
}

impl Session {
    pub fn new(heartbeat: Duration, timeout: Duration) -> Session {
        Session {
            seat: None,
            leases: 0,
            person: None,
            deadline: None,
            heartbeat,
            timeout,
            approvals: Approvals::default(),
            gone: std::collections::HashSet::new(),
        }
    }

    /// The service saw connection `conn` close.
    pub fn mark_gone(&mut self, conn: ConnId) {
        self.gone.insert(conn);
    }

    pub fn heartbeat(&self) -> Duration {
        self.heartbeat
    }

    pub fn timeout(&self) -> Duration {
        self.timeout
    }

    /// Does `conn` hold control?
    pub fn is_controller(&self, conn: ConnId) -> bool {
        self.seat.as_ref().is_some_and(|s| s.conn == Some(conn))
    }

    /// The holder's name, present or absent.
    pub fn holder(&self) -> Option<&str> {
        self.seat.as_ref().map(|s| s.name.as_str())
    }

    /// Refuse `not_controller` unless `conn` holds control.
    pub fn require_controller(&self, conn: ConnId) -> Result<(), MethodError> {
        if self.is_controller(conn) || carries_out(conn) {
            return Ok(());
        }
        let holder = self.holder().map(str::to_owned);
        let message = match &holder {
            Some(h) => format!("{h} controls this service; take control once it is released."),
            None => "This screen does not hold control; take control first.".to_owned(),
        };
        Err(
            MethodError::named(ErrorCode::Refused, "not_controller", message)
                .with_detail(json!({ "holder": holder })),
        )
    }

    /// The `controller` value: `{"name","present"}`, or null.
    pub fn controller_view(&self) -> Value {
        match &self.seat {
            Some(s) => json!({"name": s.name, "present": s.conn.is_some()}),
            None => Value::Null,
        }
    }

    /// Seconds left before an unattended live run is stopped, or `None`.
    pub fn orphan_s(&self, now: Instant, live: bool) -> Option<f64> {
        let deadline = self.deadline?;
        if !live {
            return None;
        }
        let left = deadline.saturating_duration_since(now).as_secs_f64();
        Some((left * 10.0).round() / 10.0)
    }

    /// The `session.state` result for `conn`.
    pub fn state(&self, conn: ConnId, now: Instant, live: bool) -> Value {
        let mut state = json!({
            "role": if self.is_controller(conn) { "controller" } else { "observer" },
            "controller": self.controller_view(),
            "orphan_s": self.orphan_s(now, live),
            "heartbeat_s": self.heartbeat.as_secs_f64(),
            "timeout_s": self.timeout.as_secs_f64(),
        });
        add_members(&mut state, &self.seat_members());
        add_members(&mut state, &self.approvals.members());
        state
    }

    /// What `session.changed` adds to today's members: the agent holder's and the
    /// approvals' members, or null when neither has anything to say.
    pub fn changed_members(&self) -> Value {
        let mut m = json!({});
        add_members(&mut m, &self.seat_members());
        add_members(&mut m, &self.approvals.members());
        if m.as_object().is_some_and(|o| o.is_empty()) {
            Value::Null
        } else {
            m
        }
    }

    /// The members an agent holder adds to `session.state` and `session.changed`
    /// (`holder_kind`, `level`, `scope`, `handed_by`, `stop_on`, `suspended`), or
    /// null while a person holds the seat or nobody does: those messages are then
    /// as they always were.
    pub fn seat_members(&self) -> Value {
        self.agent_seat().map_or(Value::Null, AgentSeat::members)
    }

    /// The hand-off an agent client holds the seat under now: its name and the
    /// seat's lease, new at every hand-off.
    pub fn hand_off_key(&self) -> Option<(String, String)> {
        let s = self.seat.as_ref()?;
        s.agent.as_ref()?;
        Some((s.name.clone(), s.lease.clone()))
    }

    /// The agent's seat, present or absent, while an agent client holds it.
    pub fn agent_seat(&self) -> Option<&AgentSeat> {
        self.seat.as_ref().and_then(|s| s.agent.as_ref())
    }

    pub fn agent_seat_mut(&mut self) -> Option<&mut AgentSeat> {
        self.seat.as_mut().and_then(|s| s.agent.as_mut())
    }

    /// `seat.hand_off`: the person holding the seat hands it to the agent client on
    /// connection `to`, at `level`. The caller has checked the level against the
    /// site's and the client's ceilings. The person's lease is kept, so the seat
    /// returns to them under it.
    pub fn hand_off(
        &mut self,
        from: ConnId,
        to: ConnId,
        client: AgentClient,
        level: Level,
        scope: Scope,
        stop_on: StopOn,
    ) -> Result<(), MethodError> {
        self.require_controller(from)?;
        if self.gone.contains(&to) {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "agent_not_connected",
                "That agent client's connection has closed.",
            ));
        }
        let Some(seat) = self.seat.as_ref() else {
            return Err(MethodError::internal("the holder has no seat"));
        };
        if seat.agent.is_some() {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "agent_holds",
                "An agent client holds the seat; take it back first.",
            ));
        }
        let handed_by = Hander {
            conn: from,
            name: seat.name.clone(),
            lease: seat.lease.clone(),
        };
        self.leases += 1;
        self.seat = Some(Seat {
            conn: Some(to),
            name: client.name.clone(),
            lease: new_lease(self.leases),
            agent: Some(AgentSeat {
                client,
                level,
                scope,
                stop_on,
                handed_by,
                saw_run: false,
                run_module: None,
                suspended: None,
                walk_away: false,
            }),
        });
        self.deadline = None;
        Ok(())
    }

    /// `seat.take_back`, and a person's `session.claim` while an agent client holds
    /// the seat: the person on `conn` takes it, present agent or absent, with no
    /// consent from the agent. The run, if any, goes on. The person who handed it
    /// off gets their own lease back; anyone else a new one.
    pub fn take_back(
        &mut self,
        conn: ConnId,
        name: Option<&str>,
        default_name: &str,
    ) -> Result<Claimed, MethodError> {
        let Some(agent) = self.agent_seat() else {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "no_agent_holds",
                "No agent client holds the seat; there is nothing to take back.",
            ));
        };
        let hander = agent.handed_by.clone();
        let lease = if hander.conn == conn {
            hander.lease.clone()
        } else {
            self.leases += 1;
            new_lease(self.leases)
        };
        let name = name.map(str::to_owned).unwrap_or_else(|| {
            if hander.conn == conn {
                hander.name.clone()
            } else {
                default_name.to_owned()
            }
        });
        self.seat = Some(Seat {
            conn: Some(conn),
            name,
            lease: lease.clone(),
            agent: None,
        });
        self.deadline = None;
        Ok(Claimed {
            lease,
            resumed: false,
        })
    }

    /// An agent client's `session.claim`. It never takes a free seat or a person's;
    /// it learns its lease while it holds the seat, and resumes its own seat with
    /// that lease within the timeout after a drop.
    pub fn claim_agent(
        &mut self,
        conn: ConnId,
        client: &AgentClient,
        lease: Option<&str>,
        now: Instant,
    ) -> Result<Claimed, MethodError> {
        let in_time = self.deadline.is_none_or(|d| now < d);
        if let Some(seat) = self.seat.as_mut() {
            if seat.conn == Some(conn) {
                return Ok(Claimed {
                    lease: seat.lease.clone(),
                    resumed: false,
                });
            }
            let own = seat.agent.as_ref().is_some_and(|a| {
                a.client.name == client.name && a.client.fingerprint == client.fingerprint
            });
            if seat.conn.is_none() && own && lease == Some(seat.lease.as_str()) && in_time {
                seat.conn = Some(conn);
                self.deadline = None;
                return Ok(Claimed {
                    lease: seat.lease.clone(),
                    resumed: true,
                });
            }
        }
        Err(MethodError::named(
            ErrorCode::Refused,
            "agent_cannot_claim",
            "An agent client receives the seat only from a person's hand-off; it cannot \
             claim it.",
        )
        .with_detail(json!({"holder": self.holder()})))
    }

    /// The agent's hold ends (it released the seat, its run scope ended, or its
    /// absent seat ran out of time): the seat returns to the person who handed it
    /// off if that person is still connected; otherwise it is free, as after a
    /// release (a live run is kept for the timeout). True if anything changed.
    pub fn return_seat(
        &mut self,
        connected: &dyn Fn(ConnId) -> bool,
        now: Instant,
        live: bool,
    ) -> bool {
        let Some(hander) = self.agent_seat().map(|a| a.handed_by.clone()) else {
            return false;
        };
        if connected(hander.conn) {
            self.seat = Some(Seat {
                conn: Some(hander.conn),
                name: hander.name,
                lease: hander.lease,
                agent: None,
            });
            self.deadline = None;
        } else {
            self.seat = None;
            self.deadline = live.then(|| now + self.timeout);
        }
        true
    }

    /// The lease `conn` holds control under.
    pub fn lease_of(&self, conn: ConnId) -> Option<String> {
        let seat = self.seat.as_ref().filter(|s| s.conn == Some(conn))?;
        Some(seat.lease.clone())
    }

    /// The connection holding control, while it is present.
    pub fn holder_conn(&self) -> Option<ConnId> {
        self.seat.as_ref().and_then(|s| s.conn)
    }

    /// The `session.changed` event data as connection `conn` receives it: with its own
    /// role.
    pub fn changed_for(
        conn: ConnId,
        holder: Option<ConnId>,
        controller: &Value,
        orphan_s: &Value,
    ) -> Value {
        json!({
            "role": if holder == Some(conn) { "controller" } else { "observer" },
            "controller": controller,
            "orphan_s": orphan_s,
        })
    }

    /// `session.claim`. A claim while another CONNECTED client holds control is
    /// refused `controller_held`; there is no forced takeover. A claim that presents
    /// the holder's own lease resumes it, whether the holder's old connection is
    /// absent within the timeout or still counted present: the lease is the same
    /// screen's, come back on a new connection before the service saw the old one
    /// go (a reloaded page, 2026-12-13: the seat stayed with the dead page's socket
    /// and Take Control was refused until the app was restarted). Any other claim
    /// takes the seat with a new lease.
    pub fn claim(
        &mut self,
        conn: ConnId,
        name: Option<&str>,
        lease: Option<&str>,
        default_name: &str,
        now: Instant,
    ) -> Result<Claimed, MethodError> {
        if self.agent_seat().is_some() {
            return self.take_back(conn, name, default_name);
        }
        if let Some(seat) = &self.seat {
            if let Some(holder) = seat.conn {
                if holder == conn {
                    return Ok(Claimed {
                        lease: seat.lease.clone(),
                        resumed: false,
                    });
                }
                if lease == Some(seat.lease.as_str()) {
                    let lease = seat.lease.clone();
                    let name = name.map_or_else(|| seat.name.clone(), str::to_owned);
                    self.seat = Some(Seat {
                        conn: Some(conn),
                        name,
                        lease: lease.clone(),
                        agent: None,
                    });
                    self.deadline = None;
                    return Ok(Claimed {
                        lease,
                        resumed: true,
                    });
                }
                return Err(MethodError::named(
                    ErrorCode::Refused,
                    "controller_held",
                    format!(
                        "Another client controls this service ({}). Close that client, or \
                         wait for it to release control.",
                        seat.name
                    ),
                )
                .with_detail(json!({"holder": seat.name})));
            }
        }
        let in_time = self.deadline.is_none_or(|d| now < d);
        let resumed = match (&self.seat, lease) {
            (Some(seat), Some(l)) => seat.conn.is_none() && seat.lease == l && in_time,
            _ => false,
        };
        let lease = if resumed {
            self.seat
                .as_ref()
                .map(|s| s.lease.clone())
                .unwrap_or_default()
        } else {
            self.leases += 1;
            new_lease(self.leases)
        };
        let name = name.map(str::to_owned).unwrap_or_else(|| {
            if resumed {
                self.seat
                    .as_ref()
                    .map(|s| s.name.clone())
                    .unwrap_or_default()
            } else {
                default_name.to_owned()
            }
        });
        self.seat = Some(Seat {
            conn: Some(conn),
            name,
            lease: lease.clone(),
            agent: None,
        });
        self.deadline = None;
        Ok(Claimed { lease, resumed })
    }

    /// `session.release`, or a clean close (a goodbye): control is free at once, and a
    /// live run is kept for the timeout for a client to claim. True if anything changed.
    pub fn release(&mut self, conn: ConnId, now: Instant, live: bool) -> bool {
        if !self.is_controller(conn) {
            return false;
        }
        self.seat = None;
        self.deadline = live.then(|| now + self.timeout);
        true
    }

    /// The controlling connection went without a goodbye: the seat is kept, absent,
    /// for the timeout, and the run (if any) goes on. True if anything changed.
    pub fn dropped(&mut self, conn: ConnId, now: Instant) -> bool {
        match self.seat.as_mut() {
            Some(seat) if seat.conn == Some(conn) => {
                seat.conn = None;
                self.deadline = Some(now + self.timeout);
                true
            }
            _ => false,
        }
    }

    /// Run the orphan clock. At the deadline an absent seat is given up, and a live
    /// run with nobody present in control is due its safe stop.
    pub fn expire(&mut self, now: Instant, live: bool) -> Expiry {
        self.expire_with(now, live, &|_| false)
    }

    /// [`Session::expire`], where an absent agent's seat goes back at the deadline
    /// to the person who handed it off, if `connected` says they are still here.
    pub fn expire_with(
        &mut self,
        now: Instant,
        live: bool,
        connected: &dyn Fn(ConnId) -> bool,
    ) -> Expiry {
        let Some(deadline) = self.deadline else {
            return Expiry::default();
        };
        if now < deadline {
            return Expiry::default();
        }
        let absent_agent = self
            .seat
            .as_ref()
            .is_some_and(|s| s.conn.is_none() && s.agent.is_some());
        if absent_agent
            && self
                .agent_seat()
                .is_some_and(|a| connected(a.handed_by.conn))
        {
            self.return_seat(connected, now, live);
            return Expiry {
                changed: true,
                safe_stop: false,
            };
        }
        self.deadline = None;
        if self.seat.as_ref().is_some_and(|s| s.conn.is_none()) {
            self.seat = None;
        }
        let present = self.seat.as_ref().is_some_and(|s| s.conn.is_some());
        Expiry {
            changed: true,
            safe_stop: live && !present,
        }
    }

    /// When the orphan clock runs out, if it is running.
    pub fn deadline(&self) -> Option<Instant> {
        self.deadline
    }

    /// How the run log names a connection: the controller by its name, others as an
    /// observer at their peer address.
    pub fn client_name(&self, conn: ConnId, peer: &str) -> String {
        match &self.seat {
            Some(s) if s.conn == Some(conn) && s.agent.is_some() => format!("{} (agent)", s.name),
            Some(s) if s.conn == Some(conn) => format!("{} (controller)", s.name),
            _ => format!("an observer at {peer}"),
        }
    }

    /// The operator a setup applied by `conn` names: who its run's log says is at the
    /// controls from then on. None where the setup names nobody.
    pub fn set_person(&mut self, conn: ConnId, operator: Option<&str>) {
        if let Some(s) = self.seat.as_ref().filter(|s| s.conn == Some(conn)) {
            self.person = operator.map(|p| (p.to_owned(), s.lease.clone()));
        }
    }

    /// How a run's log and its end name a connection: [`Self::client_name`], after the
    /// operator the setup names where the controller is a person's seat.
    pub fn operator_name(&self, conn: ConnId, peer: &str) -> String {
        let seat = self.client_name(conn, peer);
        match (&self.seat, &self.person) {
            (Some(s), Some((person, lease)))
                if s.conn == Some(conn) && s.agent.is_none() && s.lease == *lease =>
            {
                format!("{person} at {seat}")
            }
            _ => seat,
        }
    }
}

/// Add the members of `extra` (an object, or null for none) to `obj`.
pub fn add_members(obj: &mut Value, extra: &Value) {
    if let (Some(o), Some(e)) = (obj.as_object_mut(), extra.as_object()) {
        for (k, v) in e {
            o.insert(k.clone(), v.clone());
        }
    }
}

/// A lease token: unique in this process and not guessable from the count alone.
fn new_lease(n: u64) -> String {
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    let mix =
        (nanos as u64) ^ (n.wrapping_mul(0x9E37_79B9_7F4A_7C15)) ^ u64::from(std::process::id());
    format!("L{n}-{mix:016x}")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn session() -> Session {
        Session::new(HEARTBEAT, TIMEOUT)
    }

    #[test]
    fn every_connection_starts_as_an_observer_and_one_claim_wins() {
        let mut s = session();
        let t = Instant::now();
        assert!(!s.is_controller(1));
        assert_eq!(s.controller_view(), Value::Null);
        let c = s.claim(1, Some("Shell"), None, "peer", t).unwrap();
        assert!(!c.resumed);
        assert!(s.is_controller(1));
        let e = s.claim(2, None, None, "peer2", t).unwrap_err();
        assert_eq!(e.reason, Some("controller_held"));
        assert_eq!(e.detail.unwrap()["holder"], "Shell");
        let e = s.require_controller(2).unwrap_err();
        assert_eq!(e.reason, Some("not_controller"));
    }

    #[test]
    fn the_holders_lease_takes_the_seat_from_its_stale_connection() {
        // A reloaded page claims on its new connection before the service has seen the
        // old one go: its lease is the holder's, so the seat moves; a wrong lease does not.
        let mut s = session();
        let t = Instant::now();
        let lease = s.claim(1, Some("Shell"), None, "peer", t).unwrap().lease;
        let e = s
            .claim(2, None, Some("not-the-lease"), "peer2", t)
            .unwrap_err();
        assert_eq!(e.reason, Some("controller_held"));
        let c = s.claim(2, None, Some(&lease), "peer2", t).unwrap();
        assert!(c.resumed);
        assert_eq!(c.lease, lease);
        assert!(s.is_controller(2) && !s.is_controller(1));
        assert_eq!(
            s.controller_view(),
            json!({"name": "Shell", "present": true})
        );
        assert!(
            !s.dropped(1, t),
            "the old connection's close no longer drops the seat"
        );
        assert!(s.is_controller(2));
    }

    #[test]
    fn a_dropped_holder_resumes_with_its_lease_within_the_timeout() {
        let mut s = session();
        let t = Instant::now();
        let lease = s.claim(1, Some("Shell"), None, "peer", t).unwrap().lease;
        assert!(s.dropped(1, t));
        assert_eq!(
            s.controller_view(),
            json!({"name": "Shell", "present": false})
        );
        assert_eq!(s.orphan_s(t, true), Some(30.0));
        assert_eq!(
            s.orphan_s(t, false),
            None,
            "no countdown without a live run"
        );
        let c = s
            .claim(2, None, Some(&lease), "peer2", t + Duration::from_secs(10))
            .unwrap();
        assert!(c.resumed);
        assert_eq!(c.lease, lease);
        assert_eq!(s.holder(), Some("Shell"), "the resumed seat keeps its name");
        assert!(s.deadline().is_none());
    }

    #[test]
    fn a_claim_without_the_lease_takes_control_from_an_absent_holder() {
        let mut s = session();
        let t = Instant::now();
        let lease = s.claim(1, Some("Shell"), None, "peer", t).unwrap().lease;
        s.dropped(1, t);
        let c = s.claim(2, Some("Other"), None, "peer2", t).unwrap();
        assert!(!c.resumed);
        assert_ne!(c.lease, lease);
        assert_eq!(s.holder(), Some("Other"));
    }

    #[test]
    fn a_stale_lease_does_not_resume() {
        let mut s = session();
        let t = Instant::now();
        let lease = s.claim(1, None, None, "peer", t).unwrap().lease;
        s.dropped(1, t);
        let late = t + TIMEOUT + Duration::from_millis(1);
        let c = s.claim(2, None, Some(&lease), "peer2", late).unwrap();
        assert!(!c.resumed);
    }

    #[test]
    fn nobody_claiming_a_live_run_in_time_is_a_safe_stop() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, None, None, "peer", t).unwrap();
        s.dropped(1, t);
        assert_eq!(
            s.expire(t + Duration::from_secs(29), true),
            Expiry::default()
        );
        let e = s.expire(t + TIMEOUT, true);
        assert!(e.changed && e.safe_stop);
        assert_eq!(
            s.controller_view(),
            Value::Null,
            "the absent seat is given up"
        );
    }

    #[test]
    fn a_goodbye_frees_control_at_once_and_keeps_a_live_run_for_the_timeout() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, None, None, "peer", t).unwrap();
        assert!(s.release(1, t, true));
        assert_eq!(s.controller_view(), Value::Null);
        assert_eq!(s.orphan_s(t, true), Some(30.0));
        // Someone claims in time: no safe stop.
        s.claim(2, None, None, "peer2", t + Duration::from_secs(5))
            .unwrap();
        assert_eq!(s.expire(t + TIMEOUT, true), Expiry::default());
    }

    #[test]
    fn a_goodbye_with_no_live_run_starts_no_clock() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, None, None, "peer", t).unwrap();
        s.release(1, t, false);
        assert!(s.deadline().is_none());
        assert!(!s.expire(t + TIMEOUT, false).safe_stop);
    }

    #[test]
    fn each_connection_reads_its_own_role_in_a_change() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, Some("Shell"), None, "peer", t).unwrap();
        let (holder, seat) = (s.holder_conn(), s.controller_view());
        assert_eq!(
            Session::changed_for(1, holder, &seat, &Value::Null)["role"],
            "controller"
        );
        assert_eq!(
            Session::changed_for(2, holder, &seat, &Value::Null)["role"],
            "observer"
        );
        s.dropped(1, t);
        assert_eq!(s.holder_conn(), None, "an absent holder holds nothing");
    }

    #[test]
    fn an_observer_release_changes_nothing() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, None, None, "peer", t).unwrap();
        assert!(!s.release(2, t, true));
        assert!(s.is_controller(1));
    }

    fn agent() -> AgentClient {
        AgentClient::for_tests("Bench agent", Level::Run)
    }

    #[test]
    fn a_run_names_the_operator_of_its_setup_at_the_seat_and_never_for_another() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, Some("Shell"), None, "peer", t).unwrap();
        assert_eq!(s.operator_name(1, "p"), "Shell (controller)");
        s.set_person(2, Some("B. Person"));
        assert_eq!(s.operator_name(1, "p"), "Shell (controller)");
        s.set_person(1, Some("A. Person"));
        assert_eq!(s.operator_name(1, "p"), "A. Person at Shell (controller)");
        assert_eq!(s.client_name(1, "p"), "Shell (controller)");
        assert_eq!(s.operator_name(2, "p"), "an observer at p");
        s.hand_off(1, 9, agent(), Level::Run, Scope::Run, StopOn::default())
            .unwrap();
        assert_eq!(s.operator_name(9, "p"), "Bench agent (agent)");
        let mut s = session();
        s.claim(1, Some("Shell"), None, "peer", t).unwrap();
        s.set_person(1, Some("A. Person"));
        s.set_person(1, None);
        assert_eq!(s.operator_name(1, "p"), "Shell (controller)");
    }

    /// The person on 1 holds the seat and hands it to the agent on 9 at Run.
    fn handed(s: &mut Session, t: Instant, scope: Scope) -> String {
        let lease = s.claim(1, Some("Shell"), None, "peer", t).unwrap().lease;
        s.hand_off(1, 9, agent(), Level::Run, scope, StopOn::default())
            .unwrap();
        lease
    }

    #[test]
    fn a_hand_off_seats_the_agent_and_the_messages_say_so() {
        let mut s = session();
        let t = Instant::now();
        handed(&mut s, t, Scope::Run);
        assert!(s.is_controller(9) && !s.is_controller(1));
        assert_eq!(s.client_name(9, "peer9"), "Bench agent (agent)");
        let st = s.state(1, t, false);
        assert_eq!(st["role"], "observer");
        assert_eq!(st["holder_kind"], "agent");
        assert_eq!(st["level"], 3);
        assert_eq!(st["scope"], "run");
        assert_eq!(st["handed_by"], "Shell");
        // Only the holder hands off, and only a person's seat.
        let e = s
            .hand_off(1, 8, agent(), Level::Plan, Scope::Run, StopOn::default())
            .unwrap_err();
        assert_eq!(e.reason, Some("not_controller"));
        let e = s
            .hand_off(9, 8, agent(), Level::Plan, Scope::Run, StopOn::default())
            .unwrap_err();
        assert_eq!(e.reason, Some("agent_holds"));
    }

    #[test]
    fn a_person_seat_has_none_of_the_agent_members() {
        let mut s = session();
        let t = Instant::now();
        s.claim(1, Some("Shell"), None, "peer", t).unwrap();
        assert_eq!(s.seat_members(), Value::Null);
        let st = s.state(1, t, false);
        assert_eq!(st.as_object().unwrap().len(), 5, "{st}");
    }

    #[test]
    fn any_person_takes_the_seat_back_and_a_claim_is_a_take_back() {
        let mut s = session();
        let t = Instant::now();
        let lease = handed(&mut s, t, Scope::UntilTakenBack);
        // The one who handed off gets their own lease back.
        let c = s.claim(1, None, None, "peer", t).unwrap();
        assert_eq!(c.lease, lease);
        assert_eq!(s.holder(), Some("Shell"));
        assert!(s.agent_seat().is_none());
        // Anyone else takes it too, with a new lease.
        s.hand_off(1, 9, agent(), Level::Run, Scope::Run, StopOn::default())
            .unwrap();
        let c = s.take_back(2, None, "peer2").unwrap();
        assert_ne!(c.lease, lease);
        assert_eq!(s.holder(), Some("peer2"));
        let e = s.take_back(3, None, "peer3").unwrap_err();
        assert_eq!(e.reason, Some("no_agent_holds"));
    }

    #[test]
    fn an_agent_never_claims_but_resumes_its_own_lease() {
        let mut s = session();
        let t = Instant::now();
        let e = s.claim_agent(9, &agent(), None, t).unwrap_err();
        assert_eq!(e.reason, Some("agent_cannot_claim"), "a free seat");
        let person = s.claim(1, None, None, "peer", t).unwrap().lease;
        let e = s.claim_agent(9, &agent(), None, t).unwrap_err();
        assert_eq!(e.reason, Some("agent_cannot_claim"), "a person's seat");
        s.dropped(1, t);
        let e = s.claim_agent(9, &agent(), Some(&person), t).unwrap_err();
        assert_eq!(e.reason, Some("agent_cannot_claim"), "a person's lease");
        s.claim(1, None, Some(&person), "peer", t).unwrap();
        s.hand_off(1, 9, agent(), Level::Run, Scope::Run, StopOn::default())
            .unwrap();
        let own = s.claim_agent(9, &agent(), None, t).unwrap().lease;
        s.dropped(9, t);
        let other = AgentClient::for_tests("Other agent", Level::Run);
        let e = s.claim_agent(10, &other, Some(&own), t).unwrap_err();
        assert_eq!(e.reason, Some("agent_cannot_claim"), "another client");
        let late = t + TIMEOUT + Duration::from_millis(1);
        assert!(s.claim_agent(10, &agent(), Some(&own), late).is_err());
        let c = s
            .claim_agent(10, &agent(), Some(&own), t + Duration::from_secs(1))
            .unwrap();
        assert!(c.resumed);
        assert!(s.is_controller(10));
    }

    #[test]
    fn an_orphaned_agent_seat_goes_back_to_a_connected_person_else_the_safe_stop() {
        let mut s = session();
        let t = Instant::now();
        handed(&mut s, t, Scope::UntilTakenBack);
        s.dropped(9, t);
        let e = s.expire_with(t + TIMEOUT, true, &|c| c == 1);
        assert!(e.changed && !e.safe_stop);
        assert!(s.is_controller(1), "back with the person who handed off");
        s.hand_off(1, 9, agent(), Level::Run, Scope::Run, StopOn::default())
            .unwrap();
        s.dropped(9, t);
        let e = s.expire_with(t + TIMEOUT, true, &|_| false);
        assert!(e.changed && e.safe_stop, "nobody to return it to");
        assert_eq!(s.controller_view(), Value::Null);
    }

    #[test]
    fn a_returned_seat_goes_to_the_person_or_is_free() {
        let mut s = session();
        let t = Instant::now();
        handed(&mut s, t, Scope::Run);
        assert!(s.return_seat(&|c| c == 1, t, true));
        assert!(s.is_controller(1));
        assert!(
            !s.return_seat(&|_| true, t, true),
            "a person's seat is not returned"
        );
        s.hand_off(1, 9, agent(), Level::Run, Scope::Run, StopOn::default())
            .unwrap();
        assert!(s.return_seat(&|_| false, t, true));
        assert_eq!(s.controller_view(), Value::Null);
        assert_eq!(
            s.orphan_s(t, true),
            Some(30.0),
            "a live run is kept for the timeout"
        );
    }

    #[test]
    fn no_seat_is_handed_to_a_connection_that_closed() {
        let mut s = session();
        s.claim(1, Some("Operator"), None, "x", Instant::now())
            .unwrap();
        s.mark_gone(9);
        let e = s
            .hand_off(1, 9, agent(), Level::Run, Scope::Run, StopOn::default())
            .unwrap_err();
        assert_eq!(e.reason, Some("agent_not_connected"));
        assert_eq!(s.holder_conn(), Some(1), "the person keeps the seat");
    }
}
