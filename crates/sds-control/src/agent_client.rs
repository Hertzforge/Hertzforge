//! What the service knows of an agent client, and the site's ceiling on the seat.
//!
//! A connection's kind comes from where it arrived, never from anything the client
//! says: a connection that arrived on the agent listener ([`crate::agent_seat`])
//! carries the [`AgentClient`] its certificate matched ([`crate::server::Conn::agent`]);
//! every other connection is a person's. The site's ceiling is the station's seat
//! setting as the service last read it ([`SeatLive`]), or [`SeatOff`] when the
//! service watches no setting.

use crate::seat::Level;
use crate::seat_setting::SeatLive;

/// An installed agent client, as its connection carries it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AgentClient {
    /// The name the admin installed it under; the run log names it "<name> (agent)".
    pub name: String,
    /// The SHA-256 fingerprint of its certificate.
    pub fingerprint: String,
    /// The highest level the admin allows this client.
    pub ceiling: Level,
}

impl AgentClient {
    /// The client the station's seat setting installed under the certificate whose
    /// fingerprint is `fingerprint`, with its own ceiling (0 to 3; anything above
    /// is held to Observe, which the setting's own check never lets through).
    pub fn installed(name: &str, fingerprint: &str, ceiling: u8) -> AgentClient {
        AgentClient {
            name: name.to_owned(),
            fingerprint: fingerprint.to_owned(),
            ceiling: Level::from_number(u64::from(ceiling)).unwrap_or(Level::Observe),
        }
    }

    /// An agent client for tests: no certificate behind it.
    pub fn for_tests(name: &str, ceiling: Level) -> AgentClient {
        AgentClient {
            name: name.to_owned(),
            fingerprint: format!("test:{name}"),
            ceiling,
        }
    }
}

/// The highest level the site allows any agent client. Read each time it is
/// needed, so a station setting that changes while the service runs is seen.
pub trait SiteCeiling: Send + Sync {
    fn level(&self) -> Level;
    /// Whether the station's agent seat is on (`session.state`'s `agent_seat`).
    fn enabled(&self) -> bool {
        true
    }
    /// Whether there is a setting to say (`session.state`'s `agent_seat` is carried
    /// only then).
    fn present(&self) -> bool {
        true
    }
}

/// The seat is off: no agent client above Observe.
pub struct SeatOff;

impl SiteCeiling for SeatOff {
    fn level(&self) -> Level {
        Level::Observe
    }
    fn enabled(&self) -> bool {
        false
    }
    fn present(&self) -> bool {
        false
    }
}

/// The station's seat setting: its site ceiling while it is on, Observe while it is
/// off (or not honoured).
impl SiteCeiling for SeatLive {
    fn level(&self) -> Level {
        let s = self.get();
        if !s.enabled {
            return Level::Observe;
        }
        Level::from_number(u64::from(s.site_ceiling)).unwrap_or(Level::Observe)
    }
    fn enabled(&self) -> bool {
        self.get().enabled
    }
    fn present(&self) -> bool {
        self.get().present
    }
}

/// A fixed site ceiling.
pub struct FixedCeiling(pub Level);

impl SiteCeiling for FixedCeiling {
    fn level(&self) -> Level {
        self.0
    }
}
