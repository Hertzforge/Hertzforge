//! What the service knows of an agent client, and the site's ceiling on the seat.
//!
//! A connection's kind comes from where it arrived, never from anything the client
//! says: a connection that arrived as an agent client carries an [`AgentClient`]
//! ([`crate::server::Conn::agent`]); every other connection is a person's. The
//! station setting that installs agent clients, and the listener they arrive on,
//! fill these in; until then every connection is a person's and the site ceiling
//! is [`SeatOff`].

use crate::seat::Level;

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
}

/// The seat is off: no agent client above Observe.
pub struct SeatOff;

impl SiteCeiling for SeatOff {
    fn level(&self) -> Level {
        Level::Observe
    }
}

/// A fixed site ceiling.
pub struct FixedCeiling(pub Level);

impl SiteCeiling for FixedCeiling {
    fn level(&self) -> Level {
        self.0
    }
}
