//! Notifications (docs/agent-seat.md, "Notifications"): the channels the station's
//! seat setting names, and the queue that sends to them.
//!
//! A channel is email over SMTP (STARTTLS or TLS; a plain connection only to a relay
//! on this computer) or a generic webhook (a JSON POST over HTTPS; plain HTTP only to
//! this computer), configured by the admin command (`sds-control seat add-notify`,
//! [`crate::seat_admin`]) and never by the protocol. The setting file holds what may
//! be shown (the channel's name, kind, server and events, and its last test); the
//! secrets (a webhook's address, which often carries its token, a secret header's
//! value, an SMTP password) are in a file of their own beside it, readable by its
//! owner alone ([`SECRETS`]).
//!
//! The service sends four events: `alarm` (a run ended by an abort, a protection or
//! limit, a fault or the service's safe stop), `run_end` (any other end of a run),
//! `hand_back` (a take-back, or the seat returning from an agent client) and
//! `person` (a request for a person: an approval request, a person step, a stop
//! condition met, a series stopped). Sending never blocks the service: a message
//! is put on a bounded queue ([`QUEUE`]) with `try_send` and dropped, with a line
//! on standard error, when the queue is full. One thread of its own sends each
//! message to every channel that takes its event, each attempt bounded by
//! [`TIMEOUT`], tried [`ATTEMPTS`] times, and every outcome said on standard error
//! by channel name. No secret is ever written to a log: a failure's words have
//! every secret replaced before they are said.

use crate::seat_setting::{SeatLive, SeatPaths};
use serde_json::{json, Map, Value};
use std::collections::{HashMap, VecDeque};
use std::net::IpAddr;
use std::path::Path;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// The secrets file's name, beside the setting.
pub const SECRETS: &str = "seat_notify_secrets.json";
/// The events a channel may take, all of them by default.
pub const EVENTS: [&str; 4] = ["alarm", "run_end", "hand_back", "person"];
/// The most channels a setting holds.
pub const MAX_CHANNELS: usize = 8;
/// The messages waiting to be sent, at most.
pub const QUEUE: usize = 64;
/// How long one attempt at one channel may take.
pub const TIMEOUT: Duration = Duration::from_secs(15);
/// How many times a message is tried on a channel.
pub const ATTEMPTS: u32 = 3;
/// The waits before the second and third attempts.
pub const RETRY_AFTER: [Duration; 2] = [Duration::from_secs(2), Duration::from_secs(10)];

/// What a message is about.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Event {
    Alarm,
    RunEnd,
    HandBack,
    Person,
    /// The admin command's test of a channel (`sds-control seat test-notify`),
    /// sent to that channel alone whatever its events.
    Test,
}

impl Event {
    pub fn name(self) -> &'static str {
        match self {
            Event::Alarm => "alarm",
            Event::RunEnd => "run_end",
            Event::HandBack => "hand_back",
            Event::Person => "person",
            Event::Test => "test",
        }
    }
}

/// How an email channel's connection is secured.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Security {
    /// A plain connection upgraded with STARTTLS, which must succeed (port 587).
    StartTls,
    /// TLS from the first byte (port 465).
    Tls,
    /// No TLS: only to a relay on this computer.
    None,
}

impl Security {
    pub fn name(self) -> &'static str {
        match self {
            Security::StartTls => "starttls",
            Security::Tls => "tls",
            Security::None => "none",
        }
    }

    pub fn from_name(s: &str) -> Option<Security> {
        [Security::StartTls, Security::Tls, Security::None]
            .into_iter()
            .find(|x| x.name() == s)
    }

    /// The port when the administrator names none.
    pub fn default_port(self) -> u16 {
        match self {
            Security::StartTls => 587,
            Security::Tls => 465,
            Security::None => 25,
        }
    }
}

/// What kind of channel, and what of it the setting file holds (no secret).
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Kind {
    /// A JSON POST. The address is a secret; `host` is its host, for display.
    /// `header` names a header sent with a secret value, if any.
    Webhook {
        host: String,
        header: Option<String>,
    },
    /// Email over SMTP. `user`: the account it signs in as (its password is a
    /// secret), or none.
    Email {
        host: String,
        port: u16,
        security: Security,
        from: String,
        to: Vec<String>,
        user: Option<String>,
    },
}

/// A channel's last test, as the admin command recorded it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct LastTest {
    /// UTC, `YYYY-MM-DDTHH:MM:SSZ`.
    pub at: String,
    pub ok: bool,
    /// What answered (`HTTP 200`, `SMTP 250`), or why it failed.
    pub detail: String,
}

/// One channel of the setting.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Channel {
    pub name: String,
    pub kind: Kind,
    /// The events it takes, from [`EVENTS`].
    pub events: Vec<String>,
    pub last_test: Option<LastTest>,
}

impl Channel {
    pub fn kind_name(&self) -> &'static str {
        match self.kind {
            Kind::Webhook { .. } => "webhook",
            Kind::Email { .. } => "email",
        }
    }

    /// The server it sends to.
    pub fn host(&self) -> &str {
        match &self.kind {
            Kind::Webhook { host, .. } | Kind::Email { host, .. } => host,
        }
    }

    /// Its last test succeeded.
    pub fn tested_ok(&self) -> bool {
        self.last_test.as_ref().is_some_and(|t| t.ok)
    }

    /// It takes what a person away from the station must hear: alarms and requests
    /// for a person.
    pub fn takes_walk_away_events(&self) -> bool {
        self.wants(Event::Alarm) && self.wants(Event::Person)
    }

    pub fn wants(&self, event: Event) -> bool {
        self.events.iter().any(|e| e == event.name())
    }

    /// The channel as the setting file holds it.
    pub fn to_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("name".into(), json!(self.name));
        m.insert("kind".into(), json!(self.kind_name()));
        match &self.kind {
            Kind::Webhook { host, header } => {
                m.insert("host".into(), json!(host));
                if let Some(h) = header {
                    m.insert("header".into(), json!(h));
                }
            }
            Kind::Email {
                host,
                port,
                security,
                from,
                to,
                user,
            } => {
                m.insert("host".into(), json!(host));
                m.insert("port".into(), json!(port));
                m.insert("security".into(), json!(security.name()));
                m.insert("from".into(), json!(from));
                m.insert("to".into(), json!(to));
                if let Some(u) = user {
                    m.insert("user".into(), json!(u));
                }
            }
        }
        m.insert("events".into(), json!(self.events));
        if let Some(t) = &self.last_test {
            m.insert(
                "last_test".into(),
                json!({"at": t.at, "ok": t.ok, "detail": t.detail}),
            );
        }
        Value::Object(m)
    }

    /// What a person's screen may see of it (`seat.clients`): its name, kind,
    /// server, events and last test; never a secret, an account or an address.
    pub fn public_json(&self) -> Value {
        json!({
            "name": self.name,
            "kind": self.kind_name(),
            "host": self.host(),
            "events": self.events,
            "last_test": self.last_test.as_ref().map(|t| json!({
                "at": t.at, "ok": t.ok, "detail": t.detail,
            })),
        })
    }

    /// A channel as the setting file holds it, every member checked; unknown
    /// members are refused.
    pub fn parse(v: &Value) -> Result<Channel, String> {
        let o = v
            .as_object()
            .ok_or("a notification channel is not an object")?;
        let name = o
            .get("name")
            .and_then(Value::as_str)
            .ok_or("a notification channel has no name")?;
        crate::seat_setting::check_name(name)?;
        let kind = o.get("kind").and_then(Value::as_str);
        let known: &[&str] = match kind {
            Some("webhook") => &["name", "kind", "host", "header", "events", "last_test"],
            Some("email") => &[
                "name",
                "kind",
                "host",
                "port",
                "security",
                "from",
                "to",
                "user",
                "events",
                "last_test",
            ],
            _ => {
                return Err(format!(
                    "notification channel \"{name}\": \"kind\" is not \"webhook\" or \"email\""
                ))
            }
        };
        if let Some(k) = o.keys().find(|k| !known.contains(&k.as_str())) {
            return Err(format!(
                "notification channel \"{name}\" has a member this version does not read: \
                 \"{k}\""
            ));
        }
        let text = |k: &str| -> Result<String, String> {
            o.get(k)
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty() && !s.chars().any(char::is_control))
                .map(str::to_owned)
                .ok_or_else(|| format!("notification channel \"{name}\": \"{k}\" is not text"))
        };
        let optional = |k: &str| -> Result<Option<String>, String> {
            match o.get(k) {
                None => Ok(None),
                Some(_) => text(k).map(Some),
            }
        };
        let host = text("host")?;
        let kind = if kind == Some("webhook") {
            let header = optional("header")?;
            if let Some(h) = &header {
                check_header_name(h)?;
            }
            Kind::Webhook { host, header }
        } else {
            let security = o
                .get("security")
                .and_then(Value::as_str)
                .and_then(Security::from_name)
                .ok_or_else(|| {
                    format!(
                        "notification channel \"{name}\": \"security\" is not \"starttls\", \
                         \"tls\" or \"none\""
                    )
                })?;
            if security == Security::None && !is_loopback_host(&host) {
                return Err(format!(
                    "notification channel \"{name}\": a mail server without TLS is allowed \
                     only on this computer"
                ));
            }
            let port = o
                .get("port")
                .and_then(Value::as_u64)
                .and_then(|p| u16::try_from(p).ok())
                .filter(|p| *p > 0)
                .ok_or_else(|| {
                    format!("notification channel \"{name}\": \"port\" is not a port")
                })?;
            let to = o
                .get("to")
                .and_then(Value::as_array)
                .filter(|a| !a.is_empty())
                .ok_or_else(|| {
                    format!("notification channel \"{name}\": \"to\" is not a list of addresses")
                })?
                .iter()
                .map(|t| {
                    t.as_str().map(str::to_owned).ok_or_else(|| {
                        format!("notification channel \"{name}\": an address in \"to\" is not text")
                    })
                })
                .collect::<Result<Vec<_>, _>>()?;
            let from = text("from")?;
            for a in std::iter::once(&from).chain(&to) {
                check_address(a)?;
            }
            Kind::Email {
                host,
                port,
                security,
                from,
                to,
                user: optional("user")?,
            }
        };
        let events = parse_events(o.get("events"), name)?;
        let last_test = match o.get("last_test") {
            None => None,
            Some(t) => {
                let t = t.as_object().ok_or_else(|| {
                    format!("notification channel \"{name}\": \"last_test\" is not an object")
                })?;
                if let Some(k) = t
                    .keys()
                    .find(|k| !["at", "ok", "detail"].contains(&k.as_str()))
                {
                    return Err(format!(
                        "notification channel \"{name}\": its last test has a member this \
                         version does not read: \"{k}\""
                    ));
                }
                Some(LastTest {
                    at: t
                        .get("at")
                        .and_then(Value::as_str)
                        .unwrap_or_default()
                        .to_owned(),
                    ok: t.get("ok").and_then(Value::as_bool).ok_or_else(|| {
                        format!("notification channel \"{name}\": its last test has no \"ok\"")
                    })?,
                    detail: t
                        .get("detail")
                        .and_then(Value::as_str)
                        .unwrap_or_default()
                        .to_owned(),
                })
            }
        };
        Ok(Channel {
            name: name.to_owned(),
            kind,
            events,
            last_test,
        })
    }
}

/// The events list of a channel: absent is every event.
pub fn parse_events(v: Option<&Value>, name: &str) -> Result<Vec<String>, String> {
    let Some(v) = v else {
        return Ok(EVENTS.iter().map(|e| (*e).to_owned()).collect());
    };
    let list = v
        .as_array()
        .filter(|a| !a.is_empty())
        .ok_or_else(|| format!("notification channel \"{name}\": \"events\" is not a list"))?;
    let mut out: Vec<String> = Vec::new();
    for e in list {
        match e.as_str() {
            Some(s) if EVENTS.contains(&s) => {
                if !out.iter().any(|x| x == s) {
                    out.push(s.to_owned());
                }
            }
            _ => {
                return Err(format!(
                    "notification channel \"{name}\": an event is not one of {}",
                    EVENTS.join(", ")
                ))
            }
        }
    }
    Ok(out)
}

/// A header's name: an HTTP token.
pub fn check_header_name(h: &str) -> Result<(), String> {
    let token = !h.is_empty()
        && h.len() <= 64
        && h.bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"!#$%&'*+-.^_`|~".contains(&b));
    let reserved = [
        "host",
        "content-length",
        "content-type",
        "connection",
        "user-agent",
    ]
    .contains(&h.to_ascii_lowercase().as_str());
    if !token || reserved {
        return Err(format!(
            "\"{h}\" is not a header name a webhook may carry (letters, digits and - only, \
             and not one the request already has)"
        ));
    }
    Ok(())
}

/// An email address lettre accepts.
pub fn check_address(a: &str) -> Result<(), String> {
    a.parse::<lettre::Address>()
        .map(|_| ())
        .map_err(|_| format!("\"{a}\" is not an email address"))
}

/// A host name or address that is this computer.
pub fn is_loopback_host(host: &str) -> bool {
    let bare = host.trim_start_matches('[').trim_end_matches(']');
    bare.eq_ignore_ascii_case("localhost") || bare.parse::<IpAddr>().is_ok_and(|a| a.is_loopback())
}

/// A webhook's address, checked: HTTPS, or HTTP to this computer. Its host.
pub fn check_webhook_url(url: &str) -> Result<String, String> {
    let u = url::Url::parse(url).map_err(|_| "that is not a URL".to_owned())?;
    let host = u
        .host_str()
        .filter(|h| !h.is_empty())
        .ok_or("the URL has no host")?
        .to_owned();
    match u.scheme() {
        "https" => Ok(host),
        "http" if is_loopback_host(&host) => Ok(host),
        _ => Err("a webhook is sent over HTTPS (plain HTTP only to this computer)".into()),
    }
}

// ---- the secrets file ------------------------------------------------------------

/// The secrets by channel name: a webhook's `{"url", "header_value"}`, an email
/// channel's `{"password"}`.
pub type Secrets = Map<String, Value>;

impl SeatPaths {
    /// The notification secrets file.
    pub fn notify_secrets(&self) -> std::path::PathBuf {
        self.dir().join(SECRETS)
    }
}

/// The secrets, if the file is there. The service reads it only when it is a plain
/// file, not a link, and (on Unix) readable by its owner alone, who is root or the
/// account reading it. `admin`: the admin command (root) reads it whoever owns it.
pub fn read_secrets(paths: &SeatPaths, admin: bool) -> Result<Secrets, String> {
    let file = paths.notify_secrets();
    let m = match std::fs::symlink_metadata(&file) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(Map::new()),
        Err(e) => return Err(format!("{} cannot be read: {e}", file.display())),
        Ok(m) => m,
    };
    if m.file_type().is_symlink() || !m.is_file() {
        return Err(format!("{} is not a plain file", file.display()));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if m.mode() & 0o077 != 0 {
            return Err(format!(
                "{} can be read or written by its group or by others (mode {:o})",
                file.display(),
                m.mode() & 0o7777
            ));
        }
        let me = nix::unistd::geteuid().as_raw();
        if !admin && m.uid() != 0 && m.uid() != me {
            return Err(format!(
                "{} is owned by user {}, neither root nor this service's account",
                file.display(),
                m.uid()
            ));
        }
    }
    #[cfg(not(unix))]
    let _ = admin;
    let text = std::fs::read_to_string(&file)
        .map_err(|e| format!("{} cannot be read: {e}", file.display()))?;
    match serde_json::from_str::<Value>(&text) {
        Ok(Value::Object(m)) => Ok(m),
        _ => Err(format!("{} is not a JSON object", file.display())),
    }
}

/// Every secret string in `secret`, to keep out of what is said.
fn secret_strings(secret: &Value) -> Vec<String> {
    match secret {
        Value::Object(m) => m
            .values()
            .filter_map(Value::as_str)
            .filter(|s| !s.is_empty())
            .map(str::to_owned)
            .collect(),
        _ => Vec::new(),
    }
}

/// `words` with every secret in `secret` replaced.
pub fn scrub(words: &str, secret: &Value) -> String {
    let mut out = words.to_owned();
    for s in secret_strings(secret) {
        out = out.replace(&s, "[secret]");
        // An address's percent-encoded or path form, as an error may quote it.
        if let Ok(u) = url::Url::parse(&s) {
            let path = u.path();
            if path.len() > 1 {
                out = out.replace(path, "/[secret]");
            }
            if let Some(q) = u.query() {
                out = out.replace(q, "[secret]");
            }
        }
    }
    out
}

// ---- a message, and sending it ---------------------------------------------------

/// One notification.
#[derive(Debug, Clone, PartialEq)]
pub struct Message {
    pub event: Event,
    /// A line: an email's subject, a chat message's first words.
    pub title: String,
    pub text: String,
    pub data: Value,
    pub at_unix: f64,
    /// Sent to this channel alone, whatever its events (a test).
    pub only: Option<String>,
    /// The admin command's test request this answers ([`TEST_REQUESTED`]).
    pub request: Option<String>,
}

impl Message {
    pub fn new(
        event: Event,
        title: impl Into<String>,
        text: impl Into<String>,
        data: Value,
    ) -> Self {
        Message {
            event,
            title: title.into(),
            text: text.into(),
            data,
            at_unix: std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .map_or(0.0, |d| d.as_secs_f64()),
            only: None,
            request: None,
        }
    }

    /// A webhook's body.
    pub fn body(&self) -> Value {
        json!({
            "source": "hertzforge",
            "event": self.event.name(),
            "title": self.title,
            "text": self.text,
            "at": crate::seat_setting::utc_iso(self.at_unix),
            "data": self.data,
        })
    }

    /// The message for a run's end, from its `end.json`: an alarm when an abort, a
    /// protection or limit, a fault or the service's safe stop ended it.
    pub fn run_ended(test: &str, folder: &Path, end: &Map<String, Value>) -> Message {
        use crate::record::outcome::Reason;
        let word = end
            .get("end")
            .and_then(|e| e.get("outcome"))
            .and_then(Value::as_str)
            .unwrap_or("ended")
            .to_owned();
        let summary = end.get("outcome");
        let reason = summary
            .and_then(|o| o.get("reason"))
            .and_then(Value::as_str)
            .map(str::to_owned)
            .unwrap_or_else(|| Reason::of(&word).name().to_owned());
        let message = end
            .get("end")
            .and_then(|e| e.get("message"))
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned();
        let protection = summary.and_then(|o| o.get("protection")).cloned();
        let alarm = matches!(
            reason.as_str(),
            "abort" | "protection" | "fault" | "safe_stop"
        );
        let (event, title) = if alarm {
            (
                Event::Alarm,
                format!("Hertzforge alarm: the {test} run ended ({word})"),
            )
        } else {
            (
                Event::RunEnd,
                format!("Hertzforge: the {test} run ended ({word})"),
            )
        };
        let mut text = format!("The {test} run ended: {word}.");
        if !message.is_empty() {
            text.push(' ');
            text.push_str(&message);
        }
        text.push_str(&format!(" Run folder: {}", folder.display()));
        Message::new(
            event,
            title,
            text,
            json!({"test": test, "outcome": word, "reason": reason, "message": message,
                   "protection": protection, "folder": folder.display().to_string()}),
        )
    }
}

/// Trusted roots beyond the system's: none in use; a test adds its own server's
/// certificate (DER).
#[derive(Debug, Clone, Default)]
pub struct Roots {
    pub extra: Vec<Vec<u8>>,
}

impl Roots {
    /// The system's trusted roots and the extra ones, for the webhook.
    fn store(&self) -> rustls::RootCertStore {
        let mut store = rustls::RootCertStore::empty();
        let found = rustls_native_certs::load_native_certs();
        let _ = store.add_parsable_certificates(found.certs);
        for der in &self.extra {
            let _ = store.add(rustls::pki_types::CertificateDer::from(der.clone()));
        }
        store
    }
}

/// Send `msg` to `channel` once, with its `secret`: what answered, or why not (in
/// words that may still hold a secret; [`scrub`] them before saying them).
pub async fn deliver(
    channel: &Channel,
    secret: &Value,
    msg: &Message,
    roots: &Roots,
    timeout: Duration,
) -> Result<String, String> {
    let work = async {
        match &channel.kind {
            Kind::Webhook { header, .. } => {
                let url = secret.get("url").and_then(Value::as_str).ok_or(
                    "its address is not in the secrets file; add the channel again".to_owned(),
                )?;
                let header = match header {
                    Some(h) => Some((
                        h.as_str(),
                        secret
                            .get("header_value")
                            .and_then(Value::as_str)
                            .ok_or("its header's value is not in the secrets file".to_owned())
                            .and_then(|v| match v.chars().any(char::is_control) {
                                true => {
                                    Err("its header's value holds a control character".to_owned())
                                }
                                false => Ok(v),
                            })?,
                    )),
                    None => None,
                };
                let body = serde_json::to_vec(&msg.body()).unwrap_or_default();
                post_json(url, header, &body, roots).await
            }
            Kind::Email {
                host,
                port,
                security,
                from,
                to,
                user,
            } => {
                let password = match user {
                    Some(_) => Some(
                        secret
                            .get("password")
                            .and_then(Value::as_str)
                            .ok_or("its password is not in the secrets file".to_owned())?,
                    ),
                    None => None,
                };
                send_email(
                    host,
                    *port,
                    *security,
                    from,
                    to,
                    user.as_deref(),
                    password,
                    msg,
                    roots,
                    timeout,
                )
                .await
            }
        }
    };
    match tokio::time::timeout(timeout, work).await {
        Ok(r) => r,
        Err(_) => Err(format!("no answer within {} s", timeout.as_secs())),
    }
}

/// POST `body` to `url` (HTTP/1.1, the connection closed after it); `Ok` on a 2xx
/// answer. Redirects are not followed.
async fn post_json(
    url: &str,
    header: Option<(&str, &str)>,
    body: &[u8],
    roots: &Roots,
) -> Result<String, String> {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    check_webhook_url(url)?;
    let u = url::Url::parse(url).map_err(|_| "that is not a URL".to_owned())?;
    let https = u.scheme() == "https";
    let port = u
        .port_or_known_default()
        .unwrap_or(if https { 443 } else { 80 });
    let host = u.host_str().unwrap_or_default().to_owned();
    let bare = host
        .trim_start_matches('[')
        .trim_end_matches(']')
        .to_owned();
    let mut target = u.path().to_owned();
    if let Some(q) = u.query() {
        target.push('?');
        target.push_str(q);
    }
    let host_header = match u.port() {
        Some(p) => format!("{host}:{p}"),
        None => host.clone(),
    };
    if let Some((_, v)) = header {
        if v.contains(['\r', '\n']) {
            return Err("its header's value holds a line break".into());
        }
    }
    let mut request = format!(
        "POST {target} HTTP/1.1\r\nHost: {host_header}\r\nUser-Agent: hertzforge-station\r\n\
         Content-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n",
        body.len()
    )
    .into_bytes();
    if let Some((name, value)) = header {
        request.extend_from_slice(format!("{name}: {value}\r\n").as_bytes());
    }
    request.extend_from_slice(b"\r\n");
    request.extend_from_slice(body);
    let tcp = tokio::net::TcpStream::connect((bare.as_str(), port))
        .await
        .map_err(|e| format!("{host} could not be reached: {e}"))?;
    let mut answer = Vec::new();
    async fn exchange<S: tokio::io::AsyncRead + tokio::io::AsyncWrite + Unpin>(
        mut s: S,
        request: &[u8],
        answer: &mut Vec<u8>,
    ) -> std::io::Result<()> {
        s.write_all(request).await?;
        s.flush().await?;
        let mut buf = [0u8; 4096];
        // The status line and headers are enough; at most 16 KiB is read.
        while answer.len() < 16 * 1024 && !answer.windows(4).any(|w| w == b"\r\n\r\n") {
            let n = s.read(&mut buf).await?;
            if n == 0 {
                break;
            }
            answer.extend_from_slice(&buf[..n]);
        }
        Ok(())
    }
    if https {
        let config = rustls::ClientConfig::builder_with_provider(crate::agent_seat::provider())
            .with_safe_default_protocol_versions()
            .map_err(|e| format!("TLS could not be set up: {e}"))?
            .with_root_certificates(roots.store())
            .with_no_client_auth();
        let name = rustls::pki_types::ServerName::try_from(bare.clone())
            .map_err(|_| format!("{host} is not a name TLS can check"))?;
        let tls = tokio_rustls::TlsConnector::from(Arc::new(config))
            .connect(name, tcp)
            .await
            .map_err(|e| format!("TLS with {host} failed: {e}"))?;
        exchange(tls, &request, &mut answer).await
    } else {
        exchange(tcp, &request, &mut answer).await
    }
    .map_err(|e| format!("the exchange with {host} failed: {e}"))?;
    let line = answer
        .split(|b| *b == b'\n')
        .next()
        .map(|l| String::from_utf8_lossy(l).trim().to_owned())
        .unwrap_or_default();
    let mut parts = line.split_whitespace();
    let code = match (
        parts.next(),
        parts.next().and_then(|c| c.parse::<u16>().ok()),
    ) {
        (Some(v), Some(c)) if v.starts_with("HTTP/") => c,
        _ => return Err(format!("{host} did not answer as an HTTP server")),
    };
    if (200..300).contains(&code) {
        Ok(format!("HTTP {code}"))
    } else {
        Err(format!("the webhook answered HTTP {code}"))
    }
}

#[allow(clippy::too_many_arguments)]
async fn send_email(
    host: &str,
    port: u16,
    security: Security,
    from: &str,
    to: &[String],
    user: Option<&str>,
    password: Option<&str>,
    msg: &Message,
    roots: &Roots,
    timeout: Duration,
) -> Result<String, String> {
    use lettre::transport::smtp::authentication::Credentials;
    use lettre::transport::smtp::client::{Certificate, Tls, TlsParameters};
    use lettre::{AsyncSmtpTransport, AsyncTransport, Tokio1Executor};
    let address = |a: &str| {
        a.parse::<lettre::Address>()
            .map_err(|_| format!("\"{a}\" is not an email address"))
    };
    let envelope = lettre::address::Envelope::new(
        Some(address(from)?),
        to.iter()
            .map(|t| address(t))
            .collect::<Result<Vec<_>, _>>()?,
    )
    .map_err(|e| format!("the message could not be addressed: {e}"))?;
    let mail = mail_text(from, to, msg);
    let params = || -> Result<TlsParameters, String> {
        let mut p = TlsParameters::builder(host.to_owned());
        for der in &roots.extra {
            p = p.add_root_certificate(
                Certificate::from_der(der.clone()).map_err(|e| format!("a root: {e}"))?,
            );
        }
        p.build_rustls()
            .map_err(|e| format!("TLS could not be set up: {e}"))
    };
    let tls = match security {
        Security::StartTls => Tls::Required(params()?),
        Security::Tls => Tls::Wrapper(params()?),
        Security::None => Tls::None,
    };
    let mut transport = AsyncSmtpTransport::<Tokio1Executor>::builder_dangerous(host)
        .port(port)
        .tls(tls)
        .timeout(Some(timeout));
    if let (Some(u), Some(p)) = (user, password) {
        transport = transport.credentials(Credentials::new(u.to_owned(), p.to_owned()));
    }
    let answer = transport
        .build()
        .send_raw(&envelope, mail.as_bytes())
        .await
        .map_err(|e| format!("the mail server {host}:{port} did not take it: {e}"))?;
    Ok(format!("SMTP {}", answer.code()))
}

/// An email's text (RFC 5322): the title as its subject (an encoded word when it
/// is not ASCII), the text as a plain UTF-8 body (base64 when it is not ASCII).
pub fn mail_text(from: &str, to: &[String], msg: &Message) -> String {
    use base64::Engine;
    let b64 = |s: &str| base64::engine::general_purpose::STANDARD.encode(s.as_bytes());
    let one_line = |s: &str| -> String {
        s.chars()
            .map(|c| if c.is_control() { ' ' } else { c })
            .collect()
    };
    let title = one_line(&msg.title);
    let subject = if title.is_ascii() {
        title
    } else {
        encoded_words(&title).join("\r\n ")
    };
    let s = crate::random::record::utc_stamp(msg.at_unix);
    let days = (msg.at_unix / 86_400.0).floor() as i64;
    let weekday = ["Thu", "Fri", "Sat", "Sun", "Mon", "Tue", "Wed"][days.rem_euclid(7) as usize];
    let month = s[4..6].parse::<usize>().unwrap_or(1).clamp(1, 12);
    let months = [
        "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
    ];
    let date = format!(
        "{weekday}, {} {} {} {}:{}:{} +0000",
        &s[6..8],
        months[month - 1],
        &s[0..4],
        &s[9..11],
        &s[11..13],
        &s[13..15]
    );
    // Every line break CRLF, a lone CR included.
    let text = msg
        .text
        .replace("\r\n", "\n")
        .replace('\r', "\n")
        .replace('\n', "\r\n");
    // 7bit only when every line is ASCII and short enough (RFC 5322 allows 998
    // characters; 78 is what a reader expects); otherwise base64 in lines of 76.
    let plain = text.is_ascii() && text.split("\r\n").all(|l| l.len() <= 78);
    let (encoding, body) = if plain {
        ("7bit", text)
    } else {
        let b = b64(&text);
        let lines: Vec<&str> = b
            .as_bytes()
            .chunks(76)
            .map(|c| std::str::from_utf8(c).unwrap_or_default())
            .collect();
        ("base64", lines.join("\r\n"))
    };
    let id = format!(
        "{}.{}@hertzforge-station",
        (msg.at_unix * 1e6) as u64,
        std::process::id()
    );
    let to = to
        .iter()
        .map(|t| format!("<{t}>"))
        .collect::<Vec<_>>()
        .join(", ");
    format!(
        "From: <{from}>\r\nTo: {to}\r\nSubject: {subject}\r\nDate: {date}\r\n\
         Message-ID: <{id}>\r\nMIME-Version: 1.0\r\n\
         Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: {encoding}\r\n\
         \r\n{body}\r\n"
    )
}

/// `text` as RFC 2047 encoded words of at most 75 characters each, never splitting
/// a character: each holds at most 45 bytes of UTF-8 (60 of base64).
fn encoded_words(text: &str) -> Vec<String> {
    use base64::Engine;
    let mut words = Vec::new();
    let mut part = String::new();
    for c in text.chars() {
        if part.len() + c.len_utf8() > 45 {
            words.push(std::mem::take(&mut part));
        }
        part.push(c);
    }
    if !part.is_empty() {
        words.push(part);
    }
    words
        .iter()
        .map(|w| {
            format!(
                "=?utf-8?b?{}?=",
                base64::engine::general_purpose::STANDARD.encode(w.as_bytes())
            )
        })
        .collect()
}

/// Send `msg` to `channel` up to [`ATTEMPTS`] times; each outcome is said on
/// standard error with every secret replaced. `Ok` with what answered.
pub async fn deliver_with_retries(
    channel: &Channel,
    secret: &Value,
    msg: &Message,
    roots: &Roots,
    timeout: Duration,
    retry_after: &[Duration],
) -> Result<String, String> {
    let (event, name) = (msg.event.name(), channel.name.as_str());
    let mut last = String::new();
    for attempt in 1..=ATTEMPTS {
        match deliver(channel, secret, msg, roots, timeout).await {
            Ok(answer) => {
                eprintln!(
                    "sds-control: notification {event} sent to channel \"{name}\" ({answer})"
                );
                return Ok(answer);
            }
            Err(why) => {
                last = scrub(&why, secret);
                match retry_after
                    .get(attempt as usize - 1)
                    .filter(|_| attempt < ATTEMPTS)
                {
                    Some(wait) => {
                        eprintln!(
                            "sds-control: notification {event} to channel \"{name}\" failed \
                             (attempt {attempt} of {ATTEMPTS}): {last}; trying again in {} s",
                            wait.as_secs()
                        );
                        tokio::time::sleep(*wait).await;
                    }
                    None => break,
                }
            }
        }
    }
    eprintln!("sds-control: notification {event} to channel \"{name}\" not sent: {last}");
    Err(last)
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

// ---- the queue -------------------------------------------------------------------

/// After this many alarm or run-end messages in a row to a channel were not
/// delivered, the channel no longer counts as delivering: a walk-away series stops
/// at its next step when every channel that qualifies for it is so.
pub const LAPSE_AFTER: usize = 3;
/// The file the service writes each answered test request to, beside the setting;
/// the admin command makes it (owned by the service's account, mode 0600) and
/// reads the answer from it.
pub const RESULTS: &str = "seat_notify_results.json";
/// A channel's `last_test.detail` while the admin command waits for the service to
/// send its test: the service sends it to that channel and writes [`RESULTS`].
pub const TEST_REQUESTED: &str = "requested: the service sends it";
/// How often the queue's thread looks at the setting when nothing wakes it.
const LOOK: Duration = Duration::from_millis(250);

impl SeatPaths {
    /// The service's answers to test requests ([`RESULTS`]).
    pub fn notify_results(&self) -> std::path::PathBuf {
        self.file()
            .parent()
            .map_or_else(|| RESULTS.into(), |d| d.join(RESULTS))
    }
}

impl Event {
    /// The order messages are sent in, and kept in when a queue is full: an alarm
    /// above a request for a person or a test, above everything else.
    fn rank(self) -> u8 {
        match self {
            Event::Alarm => 2,
            Event::Person | Event::Test => 1,
            Event::RunEnd | Event::HandBack => 0,
        }
    }
}

/// The service's notification queue: cheap to clone, and a no-op when the service
/// watches no setting.
#[derive(Clone, Default)]
pub struct Notifier(Option<Arc<Shared>>);

struct Shared {
    /// Messages not yet handed to their channels.
    queue: Mutex<VecDeque<Message>>,
    cap: usize,
    wake: tokio::sync::Notify,
    dropped: AtomicU64,
    /// Per channel, whether each of its last alarm and run-end messages was
    /// delivered (at most [`LAPSE_AFTER`], newest last).
    health: Mutex<HashMap<String, VecDeque<bool>>>,
    /// What was dropped or discarded, for the service's run log and events.
    reports: Mutex<Vec<Value>>,
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    match m.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    }
}

impl Shared {
    /// Say that `msg` was dropped or discarded, and why: standard error now, the
    /// run log and an event when the service next looks ([`Notifier::take_reports`]).
    fn report(&self, msg: &Message, channel: Option<&str>, why: &str) {
        let n = self.dropped.fetch_add(1, Ordering::Relaxed) + 1;
        let to = channel.map_or(String::new(), |c| format!(" to channel \"{c}\""));
        eprintln!(
            "sds-control: notification {}{to} dropped: {why} ({n} dropped so far)",
            msg.event.name()
        );
        lock(&self.reports).push(json!({
            "event": msg.event.name(), "title": msg.title, "channel": channel, "why": why,
        }));
    }

    /// Put `msg` on `queue`, holding at most `cap`: when full, the oldest message of
    /// the lowest rank goes (a run end before a request for a person, before an
    /// alarm), or `msg` itself when it ranks below every message queued.
    fn push(&self, queue: &mut VecDeque<Message>, msg: Message, channel: Option<&str>) {
        if queue.len() >= self.cap.max(1) {
            let lowest = queue.iter().map(|m| m.event.rank()).min().unwrap_or(0);
            if msg.event.rank() < lowest {
                self.report(&msg, channel, "the queue is full of more urgent messages");
                return;
            }
            if let Some(i) = queue.iter().position(|m| m.event.rank() == lowest) {
                if let Some(old) = queue.remove(i) {
                    self.report(
                        &old,
                        channel,
                        "the queue is full; a more urgent message came",
                    );
                }
            }
        }
        queue.push_back(msg);
    }

    fn record(&self, channel: &str, event: Event, delivered: bool) {
        if !matches!(event, Event::Alarm | Event::RunEnd) {
            return;
        }
        let mut h = lock(&self.health);
        let last = h.entry(channel.to_owned()).or_default();
        last.push_back(delivered);
        while last.len() > LAPSE_AFTER {
            last.pop_front();
        }
    }
}

impl std::fmt::Debug for Notifier {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(if self.0.is_some() {
            "Notifier(on)"
        } else {
            "Notifier(none)"
        })
    }
}

impl PartialEq for Notifier {
    fn eq(&self, other: &Self) -> bool {
        match (&self.0, &other.0) {
            (Some(a), Some(b)) => Arc::ptr_eq(a, b),
            (None, None) => true,
            _ => false,
        }
    }
}

/// How the queue's thread sends: the timeout of an attempt, the waits between
/// attempts, the extra roots, the most messages held per queue. [`Notifier::start`]
/// uses the constants.
#[derive(Debug, Clone)]
pub struct Sending {
    pub timeout: Duration,
    pub retry_after: Vec<Duration>,
    pub roots: Roots,
    pub queue: usize,
}

impl Default for Sending {
    fn default() -> Self {
        Sending {
            timeout: TIMEOUT,
            retry_after: RETRY_AFTER.to_vec(),
            roots: Roots::default(),
            queue: QUEUE,
        }
    }
}

impl Notifier {
    /// No queue: nothing is sent.
    pub fn none() -> Notifier {
        Notifier(None)
    }

    /// The queue, and its thread, sending to the channels `live` names (while the
    /// seat is on) with the secrets in `paths`' folder.
    pub fn start(paths: SeatPaths, live: SeatLive) -> Notifier {
        Notifier::start_with(paths, live, Sending::default())
    }

    /// As [`Notifier::start`], sending as `sending` says. One task per channel, so a
    /// channel that never answers holds up no other.
    pub fn start_with(paths: SeatPaths, live: SeatLive, sending: Sending) -> Notifier {
        let shared = Arc::new(Shared {
            queue: Mutex::new(VecDeque::new()),
            cap: sending.queue.max(1),
            wake: tokio::sync::Notify::new(),
            dropped: AtomicU64::new(0),
            health: Mutex::new(HashMap::new()),
            reports: Mutex::new(Vec::new()),
        });
        let s = shared.clone();
        let started = std::thread::Builder::new()
            .name("notifications".into())
            .spawn(move || {
                let rt = match tokio::runtime::Builder::new_current_thread()
                    .enable_all()
                    .build()
                {
                    Ok(rt) => rt,
                    Err(e) => {
                        eprintln!("sds-control: notifications cannot be sent: {e}");
                        return;
                    }
                };
                rt.block_on(dispatch(s, paths, live, Arc::new(sending)));
            });
        if let Err(e) = started {
            eprintln!("sds-control: notifications cannot be sent: {e}");
            return Notifier(None);
        }
        Notifier(Some(shared))
    }

    /// Put `msg` on the queue; never waits. A full queue drops its least urgent
    /// message, never silently ([`Notifier::take_reports`]).
    pub fn send(&self, msg: Message) {
        let Some(s) = &self.0 else {
            return;
        };
        {
            let mut q = lock(&s.queue);
            s.push(&mut q, msg, None);
        }
        s.wake.notify_one();
    }

    /// `send` of a new message.
    pub fn notify(
        &self,
        event: Event,
        title: impl Into<String>,
        text: impl Into<String>,
        data: Value,
    ) {
        if self.0.is_some() {
            self.send(Message::new(event, title, text, data));
        }
    }

    /// How many messages were dropped or discarded.
    pub fn dropped(&self) -> u64 {
        self.0
            .as_ref()
            .map_or(0, |s| s.dropped.load(Ordering::Relaxed))
    }

    /// What was dropped or discarded since the last call: `{"event","title",
    /// "channel","why"}` each.
    pub fn take_reports(&self) -> Vec<Value> {
        self.0
            .as_ref()
            .map_or_else(Vec::new, |s| std::mem::take(&mut *lock(&s.reports)))
    }

    /// Whether channel `name`'s last [`LAPSE_AFTER`] alarm and run-end messages were
    /// all not delivered.
    pub fn lapsed(&self, name: &str) -> bool {
        let Some(s) = &self.0 else {
            return false;
        };
        lock(&s.health)
            .get(name)
            .is_some_and(|h| h.len() >= LAPSE_AFTER && h.iter().all(|ok| !ok))
    }
}

/// One channel's own queue, drained by its own task.
struct Lane {
    queue: Arc<Mutex<VecDeque<Message>>>,
    wake: Arc<tokio::sync::Notify>,
}

/// The queue's thread: hand each message to the lane of every channel that takes
/// it, start a lane's task when it has none, send the test each new request asks
/// for, and discard (and say so) what waits while the seat is off.
async fn dispatch(shared: Arc<Shared>, paths: SeatPaths, live: SeatLive, sending: Arc<Sending>) {
    let mut lanes: HashMap<String, Lane> = HashMap::new();
    let mut answered: HashMap<String, String> = HashMap::new();
    loop {
        let _ = tokio::time::timeout(LOOK, shared.wake.notified()).await;
        let summary = live.get();
        let msgs: Vec<Message> = lock(&shared.queue).drain(..).collect();
        if !summary.enabled {
            for m in &msgs {
                shared.report(m, None, "the agent seat is off; discarded");
            }
            for (name, lane) in &lanes {
                for m in lock(&lane.queue).drain(..) {
                    shared.report(&m, Some(name), "the agent seat is off; discarded");
                }
            }
            continue;
        }
        let mut msgs = msgs;
        for c in &summary.notify {
            let Some(t) = &c.last_test else { continue };
            if t.ok || !t.detail.starts_with(TEST_REQUESTED) {
                continue;
            }
            let key = format!("{} {}", t.at, t.detail);
            if answered.get(&c.name) == Some(&key) {
                continue;
            }
            answered.insert(c.name.clone(), key.clone());
            let mut m = Message::new(
                Event::Test,
                format!("Hertzforge: a test of notification channel {}", c.name),
                "This is a test message from the Hertzforge control service, asked for by \
                 the station's admin command. Alarms, run ends, hand-backs and requests for \
                 a person will come this way.",
                json!({"channel": c.name}),
            );
            m.only = Some(c.name.clone());
            m.request = Some(key);
            msgs.push(m);
        }
        for m in msgs {
            for c in summary.notify.iter().filter(|c| match &m.only {
                Some(n) => &c.name == n,
                None => c.wants(m.event),
            }) {
                let lane = lanes.entry(c.name.clone()).or_insert_with(|| {
                    let lane = Lane {
                        queue: Arc::new(Mutex::new(VecDeque::new())),
                        wake: Arc::new(tokio::sync::Notify::new()),
                    };
                    tokio::spawn(drain_lane(
                        c.name.clone(),
                        lane.queue.clone(),
                        lane.wake.clone(),
                        shared.clone(),
                        paths.clone(),
                        live.clone(),
                        sending.clone(),
                    ));
                    lane
                });
                {
                    let mut q = lock(&lane.queue);
                    shared.push(&mut q, m.clone(), Some(&c.name));
                }
                lane.wake.notify_one();
            }
        }
    }
}

/// One channel's task: send its most urgent message (the oldest of that rank), one
/// at a time, while the channel is in the setting and the seat is on.
async fn drain_lane(
    name: String,
    queue: Arc<Mutex<VecDeque<Message>>>,
    wake: Arc<tokio::sync::Notify>,
    shared: Arc<Shared>,
    paths: SeatPaths,
    live: SeatLive,
    sending: Arc<Sending>,
) {
    loop {
        let next = {
            let mut q = lock(&queue);
            let top = q.iter().map(|m| m.event.rank()).max();
            top.and_then(|r| q.iter().position(|m| m.event.rank() == r))
                .and_then(|i| q.remove(i))
        };
        let Some(msg) = next else {
            let _ = tokio::time::timeout(LOOK, wake.notified()).await;
            continue;
        };
        let summary = live.get();
        let Some(channel) = summary.notify.iter().find(|c| c.name == name) else {
            shared.report(&msg, Some(&name), "the channel was removed; discarded");
            continue;
        };
        if !summary.enabled {
            shared.report(&msg, Some(&name), "the agent seat is off; discarded");
            continue;
        }
        let secrets = match read_secrets(&paths, false) {
            Ok(s) => s,
            Err(why) => {
                eprintln!("sds-control: the notification secrets are not read: {why}");
                Map::new()
            }
        };
        let secret = secrets.get(&name).cloned().unwrap_or(Value::Null);
        let sent = deliver_with_retries(
            channel,
            &secret,
            &msg,
            &sending.roots,
            sending.timeout,
            &sending.retry_after,
        )
        .await;
        shared.record(&name, msg.event, sent.is_ok());
        if let Some(request) = &msg.request {
            answer_test(&paths, &name, request, &sent);
        }
    }
}

/// Write the outcome of test request `request` to [`RESULTS`], which the admin
/// command made for the service: in place (the folder is not the service's), and
/// only into a plain file this account owns.
fn answer_test(paths: &SeatPaths, name: &str, request: &str, sent: &Result<String, String>) {
    let file = paths.notify_results();
    let written = (|| -> Result<(), String> {
        let meta = std::fs::symlink_metadata(&file).map_err(|e| e.to_string())?;
        if !meta.file_type().is_file() {
            return Err("not a plain file".into());
        }
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            let me = nix::unistd::geteuid().as_raw();
            if meta.uid() != me {
                return Err("not this account's".into());
            }
        }
        let mut all: Map<String, Value> = std::fs::read(&file)
            .ok()
            .and_then(|b| serde_json::from_slice(&b).ok())
            .unwrap_or_default();
        let (ok, detail) = match sent {
            Ok(a) => (true, a.clone()),
            Err(why) => (false, why.clone()),
        };
        all.insert(
            name.to_owned(),
            json!({"request": request, "ok": ok, "detail": detail,
                   "at": crate::seat_setting::utc_iso(now_unix())}),
        );
        let text = serde_json::to_vec_pretty(&Value::Object(all)).map_err(|e| e.to_string())?;
        use std::io::Write;
        let mut f = std::fs::OpenOptions::new()
            .write(true)
            .truncate(true)
            .open(&file)
            .map_err(|e| e.to_string())?;
        f.write_all(&text).map_err(|e| e.to_string())
    })();
    if let Err(why) = written {
        eprintln!(
            "sds-control: the test of channel \"{name}\" could not be answered in {}: {why}",
            file.display()
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hook() -> Channel {
        Channel {
            name: "lab".into(),
            kind: Kind::Webhook {
                host: "hooks.example.org".into(),
                header: Some("X-Key".into()),
            },
            events: vec!["alarm".into()],
            last_test: Some(LastTest {
                at: "2026-12-09T10:00:00Z".into(),
                ok: true,
                detail: "HTTP 200".into(),
            }),
        }
    }

    #[test]
    fn a_channel_reads_back_as_written_and_unknown_members_are_refused() {
        let c = hook();
        assert_eq!(Channel::parse(&c.to_json()).unwrap(), c);
        let mut j = c.to_json();
        j["url"] = json!("https://hooks.example.org/secret");
        assert!(Channel::parse(&j).unwrap_err().contains("\"url\""));
        let mut j = c.to_json();
        j["events"] = json!(["alarm", "everything"]);
        assert!(Channel::parse(&j).is_err());
    }

    #[test]
    fn a_setting_without_channels_is_the_file_it_was() {
        let s = crate::seat_setting::Setting::default();
        let j = s.to_json();
        assert!(
            j.get("notify").is_none() && j.get("walk_away").is_none(),
            "{j}"
        );
        let mut on = s.clone();
        on.walk_away = true;
        on.notify.push(hook());
        let back = crate::seat_setting::Setting::parse(&on.to_json().to_string()).unwrap();
        assert_eq!(back.notify, on.notify);
        assert!(back.walk_away);
    }

    #[test]
    fn secrets_are_scrubbed_from_what_is_said() {
        let secret = json!({"url": "https://hooks.example.org/services/T0/B1/XyZ?k=abc",
                            "header_value": "s3cr3t"});
        let said = scrub(
            "POST https://hooks.example.org/services/T0/B1/XyZ?k=abc failed; key s3cr3t; \
             path /services/T0/B1/XyZ",
            &secret,
        );
        for s in ["XyZ", "s3cr3t", "k=abc"] {
            assert!(!said.contains(s), "{said}");
        }
    }

    #[test]
    fn a_run_end_is_an_alarm_when_an_abort_or_protection_ended_it() {
        let end = |word: &str, reason: &str| {
            let v = json!({"end": {"outcome": word, "message": "m"},
                           "outcome": {"reason": reason}});
            v.as_object().unwrap().clone()
        };
        let f = Path::new("/data/run");
        assert_eq!(
            Message::run_ended("random", f, &end("completed", "completed")).event,
            Event::RunEnd
        );
        assert_eq!(
            Message::run_ended("random", f, &end("operator_stop", "stop")).event,
            Event::RunEnd
        );
        for (w, r) in [
            ("operator_abort", "abort"),
            ("aborted", "protection"),
            ("fault", "fault"),
            ("safe_stop", "safe_stop"),
        ] {
            assert_eq!(
                Message::run_ended("random", f, &end(w, r)).event,
                Event::Alarm,
                "{w}"
            );
        }
    }

    #[test]
    fn an_email_carries_its_date_subject_and_body() {
        // 2026-12-09 is a Wednesday.
        let mut m = Message::new(Event::RunEnd, "Run ended\nnow", "line 1\nline 2", json!({}));
        m.at_unix = 1_796_774_400.0 + 3_661.0;
        let t = mail_text("a@b.org", &["c@d.org".into(), "e@f.org".into()], &m);
        assert!(
            t.contains("Date: Wed, 09 Dec 2026 01:01:01 +0000\r\n"),
            "{t}"
        );
        assert!(t.contains("Subject: Run ended now\r\n"), "{t}");
        assert!(t.contains("To: <c@d.org>, <e@f.org>\r\n"), "{t}");
        assert!(t.ends_with("\r\n\r\nline 1\r\nline 2\r\n"), "{t}");
        m.title = "Lauf beendet: Prüfung".into();
        m.text = "Prüfung".into();
        let t = mail_text("a@b.org", &["c@d.org".into()], &m);
        assert!(t.contains("Subject: =?utf-8?b?"), "{t}");
        assert!(t.contains("Content-Transfer-Encoding: base64\r\n"), "{t}");
        assert!(t.is_ascii());
        // A long subject folds into encoded words of at most 75 characters; a
        // long line or a lone CR goes as base64 with CRLF line ends.
        m.title = "Prüfung beendet ".repeat(12);
        m.text = format!("{}\rsecond", "x".repeat(2000));
        let t = mail_text("a@b.org", &["c@d.org".into()], &m);
        let head = t.split("\r\n\r\n").next().unwrap();
        let subject: Vec<&str> = head
            .split("\r\n")
            .skip_while(|l| !l.starts_with("Subject:"))
            .take_while(|l| l.starts_with("Subject:") || l.starts_with(' '))
            .collect();
        assert!(subject.len() > 2, "{head}");
        let mut decoded = String::new();
        for l in &subject {
            let w = l.trim_start_matches("Subject:").trim();
            assert!(w.len() <= 75, "{w}");
            let b = w.trim_start_matches("=?utf-8?b?").trim_end_matches("?=");
            use base64::Engine;
            let bytes = base64::engine::general_purpose::STANDARD.decode(b).unwrap();
            decoded.push_str(std::str::from_utf8(&bytes).unwrap());
        }
        assert_eq!(decoded, m.title);
        assert!(t.lines().all(|l| l.len() <= 998), "a line is too long");
        assert!(!t.replace("\r\n", "").contains('\r'), "a lone CR");
        let body = t.split("\r\n\r\n").nth(1).unwrap().replace("\r\n", "");
        use base64::Engine;
        let text = base64::engine::general_purpose::STANDARD
            .decode(body)
            .unwrap();
        assert_eq!(
            String::from_utf8(text).unwrap(),
            format!("{}\r\nsecond", "x".repeat(2000))
        );
    }
}
