//! SCPI over raw TCP (the port 5025 style), over a serial line and over USB (USBTMC,
//! [`crate::usbtmc`]): text commands, one per line, and one line of answer to each
//! query.
//!
//! Station list entry (`driver` `scpi`):
//!
//! - `transport`: `{"tcp": "host:port"}`, `{"serial": "/dev/ttyUSB0", "baud": 9600}`
//!   or `{"usb": "VVVV:PPPP"}` (`"VVVV:PPPP:SERIAL"` to pick one of two alike);
//! - `terminator`: what ends each line sent, `"\n"` (the default) or `"\r\n"`; an answer
//!   ends at a line feed, and a carriage return before it is dropped;
//! - `check_errors`: ask `SYST:ERR?` after each command and fail on any error the
//!   instrument reports (default false);
//! - `readings`: `[{"name", "unit", "query"}]`, each query answering a number;
//! - `commands`: `[{"name", "send", "args"}]` (no answer) or `[{"name", "query", "args",
//!   "reply"}]` (`reply` `text`, the default, or `number`). `args` names each argument
//!   and its type (`number`, `integer`, `boolean`, `string`), and the command's text puts
//!   each where `{name}` stands: `"SOUR:TEMP {c}"`.
//!
//! Every write and every answer is bounded by the entry's `timeout_s`. A timeout or a
//! broken connection closes the connection, so a late answer is never taken for the
//! next query's; the next call opens it again. Name lookup of a TCP host is not bounded
//! (give an address to avoid it); it happens on the instrument's own thread.

use crate::usbtmc::{self, UsbAddress};
use crate::{ArgType, CommandSpec, Error, Instrument, ReadingSpec};
use serde_json::{json, Map, Value};
use std::io::{self, Read, Write};
use std::net::{SocketAddr, TcpStream, ToSocketAddrs};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError};
use std::time::{Duration, Instant};

/// The driver's name in the station list.
pub const DRIVER: &str = "scpi";
/// The longest answer taken.
pub const MAX_REPLY: usize = 64 * 1024;

/// How the instrument is reached.
#[derive(Debug, Clone, PartialEq)]
pub enum Transport {
    Tcp { address: String },
    Serial { path: String, baud: u32 },
    Usb { address: UsbAddress },
}

/// What a query command answers.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ReplyKind {
    Text,
    Number,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ScpiCommand {
    pub spec: CommandSpec,
    pub text: String,
    /// `None` for a command with no answer.
    pub reply: Option<ReplyKind>,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ScpiReading {
    pub spec: ReadingSpec,
    pub query: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ScpiSettings {
    pub transport: Transport,
    pub timeout: Duration,
    pub terminator: String,
    pub check_errors: bool,
    pub readings: Vec<ScpiReading>,
    pub commands: Vec<ScpiCommand>,
}

/// A line's text: no line breaks, and no `;` (which would start another command).
pub(crate) fn plain_text(s: &str) -> bool {
    !s.chars().any(|c| c.is_control() || c == ';')
}

/// The `{name}` places in a command's text.
fn places(text: &str) -> Result<Vec<String>, String> {
    let mut out = Vec::new();
    let mut rest = text;
    while let Some(i) = rest.find('{') {
        let after = &rest[i + 1..];
        let j = after
            .find('}')
            .ok_or_else(|| format!("\"{text}\" has a \"{{\" with no \"}}\""))?;
        out.push(after[..j].to_owned());
        rest = &after[j + 1..];
    }
    if rest.contains('}') {
        return Err(format!("\"{text}\" has a \"}}\" with no \"{{\""));
    }
    Ok(out)
}

impl ScpiSettings {
    /// The settings from a station list entry's members, with its timeout.
    pub fn from_entry(o: &Map<String, Value>, timeout: Duration) -> Result<ScpiSettings, String> {
        let text = |v: &Value, what: &str| -> Result<String, String> {
            v.as_str()
                .filter(|s| !s.is_empty() && plain_text(s))
                .map(str::to_owned)
                .ok_or_else(|| format!("{what} is a non-empty line of text with no \";\""))
        };
        let transport = match o.get("transport").and_then(Value::as_object) {
            Some(t) if t.len() == 1 && t.contains_key("tcp") => Transport::Tcp {
                address: text(&t["tcp"], "\"transport.tcp\"")?,
            },
            Some(t)
                if t.contains_key("serial") && t.keys().all(|k| k == "serial" || k == "baud") =>
            {
                let baud = match t.get("baud") {
                    None => 9600,
                    Some(b) => b
                        .as_u64()
                        .filter(|b| *b > 0 && *b <= u64::from(u32::MAX))
                        .ok_or("\"transport.baud\" is a whole number above 0")?
                        as u32,
                };
                Transport::Serial {
                    path: text(&t["serial"], "\"transport.serial\"")?,
                    baud,
                }
            }
            Some(t) if t.len() == 1 && t.contains_key("usb") => Transport::Usb {
                address: UsbAddress::parse(&text(&t["usb"], "\"transport.usb\"")?)?,
            },
            _ => {
                return Err("\"transport\" is {\"tcp\": \"host:port\"}, {\"serial\": \
                            \"/dev/...\", \"baud\": 9600} or {\"usb\": \"VVVV:PPPP\"}"
                    .into())
            }
        };
        let terminator = match o.get("terminator").and_then(Value::as_str) {
            None if o.get("terminator").is_none() => "\n".to_owned(),
            Some(t @ ("\n" | "\r\n")) => t.to_owned(),
            _ => return Err("\"terminator\" is \"\\n\" or \"\\r\\n\"".into()),
        };
        let check_errors = match o.get("check_errors") {
            None => false,
            Some(Value::Bool(b)) => *b,
            Some(_) => return Err("\"check_errors\" is true or false".into()),
        };
        let mut readings = Vec::new();
        for (k, r) in o
            .get("readings")
            .and_then(Value::as_array)
            .map_or(&[][..], Vec::as_slice)
            .iter()
            .enumerate()
        {
            let r = r
                .as_object()
                .ok_or_else(|| format!("reading {k} is an object"))?;
            if let Some(x) = r
                .keys()
                .find(|x| !["name", "unit", "query"].contains(&x.as_str()))
            {
                return Err(format!("reading {k} has no member \"{x}\""));
            }
            let name = text(
                r.get("name").unwrap_or(&Value::Null),
                "a reading's \"name\"",
            )?;
            readings.push(ScpiReading {
                spec: ReadingSpec::new(
                    &name,
                    &text(
                        r.get("unit").unwrap_or(&Value::Null),
                        "a reading's \"unit\"",
                    )?,
                ),
                query: text(
                    r.get("query").unwrap_or(&Value::Null),
                    "a reading's \"query\"",
                )?,
            });
        }
        let mut commands: Vec<ScpiCommand> = Vec::new();
        for (k, c) in o
            .get("commands")
            .and_then(Value::as_array)
            .map_or(&[][..], Vec::as_slice)
            .iter()
            .enumerate()
        {
            let c = c
                .as_object()
                .ok_or_else(|| format!("command {k} is an object"))?;
            if let Some(x) = c
                .keys()
                .find(|x| !["name", "send", "query", "args", "reply"].contains(&x.as_str()))
            {
                return Err(format!("command {k} has no member \"{x}\""));
            }
            let name = text(
                c.get("name").unwrap_or(&Value::Null),
                "a command's \"name\"",
            )?;
            if commands.iter().any(|x| x.spec.name == name) {
                return Err(format!("the command \"{name}\" is given twice"));
            }
            let (line, query) = match (c.get("send"), c.get("query")) {
                (Some(s), None) => (text(s, "a command's \"send\"")?, false),
                (None, Some(q)) => (text(q, "a command's \"query\"")?, true),
                _ => {
                    return Err(format!(
                        "command \"{name}\" has \"send\" or \"query\", not both"
                    ))
                }
            };
            let reply = match (query, c.get("reply").map(Value::as_str)) {
                (false, None) => None,
                (true, None | Some(Some("text"))) => Some(ReplyKind::Text),
                (true, Some(Some("number"))) => Some(ReplyKind::Number),
                _ => {
                    return Err(format!(
                        "command \"{name}\": \"reply\" is \"text\" or \"number\", on a query"
                    ))
                }
            };
            let mut args = Vec::new();
            if let Some(a) = c.get("args") {
                let a = a
                    .as_object()
                    .ok_or_else(|| format!("command \"{name}\": \"args\" is an object"))?;
                for (n, t) in a {
                    let t = t.as_str().and_then(ArgType::from_name).ok_or_else(|| {
                        format!(
                            "command \"{name}\": argument \"{n}\" is number, integer, boolean \
                             or string"
                        )
                    })?;
                    args.push((n.clone(), t));
                }
            }
            for p in places(&line)? {
                if !args.iter().any(|(n, _)| *n == p) {
                    return Err(format!(
                        "command \"{name}\" puts \"{{{p}}}\" in its text, which is not one of \
                         its args"
                    ));
                }
            }
            commands.push(ScpiCommand {
                spec: CommandSpec {
                    name,
                    args,
                    bounds: Vec::new(),
                },
                text: line,
                reply,
            });
        }
        Ok(ScpiSettings {
            transport,
            timeout,
            terminator,
            check_errors,
            readings,
            commands,
        })
    }
}

/// A connection that sends and receives within a deadline.
pub trait Link: Send {
    fn send(&mut self, bytes: &[u8], deadline: Instant) -> io::Result<()>;
    /// Bytes received, `Ok(0)` when the other end has closed.
    fn recv(&mut self, buf: &mut [u8], deadline: Instant) -> io::Result<usize>;
}

fn remaining(deadline: Instant) -> io::Result<Duration> {
    let left = deadline.saturating_duration_since(Instant::now());
    if left.is_zero() {
        return Err(io::Error::new(io::ErrorKind::TimedOut, "no time left"));
    }
    Ok(left.max(Duration::from_millis(1)))
}

impl Link for TcpStream {
    fn send(&mut self, bytes: &[u8], deadline: Instant) -> io::Result<()> {
        self.set_write_timeout(Some(remaining(deadline)?))?;
        self.write_all(bytes)
    }

    fn recv(&mut self, buf: &mut [u8], deadline: Instant) -> io::Result<usize> {
        self.set_read_timeout(Some(remaining(deadline)?))?;
        self.read(buf)
    }
}

impl Link for Box<dyn serialport::SerialPort> {
    fn send(&mut self, bytes: &[u8], deadline: Instant) -> io::Result<()> {
        self.set_timeout(remaining(deadline)?)?;
        self.write_all(bytes)?;
        self.flush()
    }

    fn recv(&mut self, buf: &mut [u8], deadline: Instant) -> io::Result<usize> {
        self.set_timeout(remaining(deadline)?)?;
        self.read(buf)
    }
}

fn io_error(e: &io::Error, what: &str) -> Error {
    match e.kind() {
        io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock => {
            Error::Timeout(format!("{what}: no answer in time"))
        }
        _ => Error::Io(format!("{what}: {e}")),
    }
}

/// A SCPI instrument.
pub struct Scpi {
    s: ScpiSettings,
    link: Option<Box<dyn Link>>,
    /// A host name's lookup still under way, from a connection that gave up on it.
    lookup: Option<Lookup>,
}

/// A host name's lookup on a thread of its own: the system's resolver has no
/// timeout, so the connection waits for its answer at most its own.
type Lookup = Receiver<io::Result<Vec<SocketAddr>>>;

/// `address`'s first address, waiting at most `timeout` for a name to be looked
/// up by `look` (on a thread of its own; a literal address needs none). A lookup
/// that outlives its wait is kept in `pending`, and the next call waits on it
/// rather than starting another, so a resolver that hangs holds one thread.
fn resolve(
    address: &str,
    timeout: Duration,
    pending: &mut Option<Lookup>,
    look: impl FnOnce(String) -> io::Result<Vec<SocketAddr>> + Send + 'static,
) -> Result<SocketAddr, Error> {
    if let Ok(a) = address.parse::<SocketAddr>() {
        return Ok(a);
    }
    let rx = match pending.take() {
        Some(rx) => rx,
        None => {
            let (tx, rx) = mpsc::channel();
            let a = address.to_owned();
            std::thread::Builder::new()
                .name("instrument-lookup".into())
                .spawn(move || {
                    let _ = tx.send(look(a));
                })
                .map_err(|e| Error::Io(format!("{address}: the lookup could not start: {e}")))?;
            rx
        }
    };
    match rx.recv_timeout(timeout) {
        Ok(Ok(addrs)) => addrs
            .into_iter()
            .next()
            .ok_or_else(|| Error::Io(format!("{address} names no address"))),
        Ok(Err(e)) => Err(Error::Io(format!("{address}: {e}"))),
        Err(RecvTimeoutError::Timeout) => {
            *pending = Some(rx);
            Err(Error::Timeout(format!(
                "{address}: the name was not looked up within {} s",
                timeout.as_secs_f64()
            )))
        }
        Err(RecvTimeoutError::Disconnected) => Err(Error::Io(format!(
            "{address}: the lookup ended with no answer"
        ))),
    }
}

impl Scpi {
    pub fn new(s: ScpiSettings) -> Scpi {
        Scpi {
            s,
            link: None,
            lookup: None,
        }
    }

    /// An instrument on a connection already open (a test's, or a port opened
    /// elsewhere). Should it break, the settings' transport opens the next.
    pub fn with_link(s: ScpiSettings, link: Box<dyn Link>) -> Scpi {
        Scpi {
            s,
            link: Some(link),
            lookup: None,
        }
    }

    /// Open the transport; a TCP connection's lookup and connect together take at
    /// most the timeout.
    fn open(&mut self) -> Result<Box<dyn Link>, Error> {
        match &self.s.transport {
            Transport::Tcp { address } => {
                let started = Instant::now();
                let addr = resolve(address, self.s.timeout, &mut self.lookup, |a| {
                    a.to_socket_addrs().map(Iterator::collect)
                })?;
                let left = self
                    .s
                    .timeout
                    .saturating_sub(started.elapsed())
                    .max(Duration::from_millis(1));
                let stream = TcpStream::connect_timeout(&addr, left)
                    .map_err(|e| io_error(&e, &format!("connecting to {address}")))?;
                let _ = stream.set_nodelay(true);
                Ok(Box::new(stream))
            }
            Transport::Serial { path, baud } => {
                let port = serialport::new(path, *baud)
                    .timeout(self.s.timeout)
                    .open()
                    .map_err(|e| Error::Io(format!("{path}: {e}")))?;
                Ok(Box::new(port))
            }
            Transport::Usb { address } => usbtmc::open(address, self.s.timeout),
        }
    }

    /// Send one line; with `answer`, read one line back. A failure closes the link.
    fn exchange(&mut self, line: &str, answer: bool) -> Result<Option<String>, Error> {
        let r = self.exchange_once(line, answer);
        if r.is_err() {
            self.link = None;
        }
        r
    }

    fn exchange_once(&mut self, line: &str, answer: bool) -> Result<Option<String>, Error> {
        let deadline = Instant::now() + self.s.timeout;
        if self.link.is_none() {
            self.link = Some(self.open()?);
        }
        let link = self.link.as_mut().expect("opened above");
        let mut bytes = line.as_bytes().to_vec();
        bytes.extend_from_slice(self.s.terminator.as_bytes());
        link.send(&bytes, deadline)
            .map_err(|e| io_error(&e, &format!("sending {line}")))?;
        if !answer {
            return Ok(None);
        }
        let mut got = Vec::new();
        let mut buf = [0u8; 1024];
        loop {
            let n = link
                .recv(&mut buf, deadline)
                .map_err(|e| io_error(&e, line))?;
            if n == 0 {
                return Err(Error::Io(format!(
                    "{line}: the instrument closed the connection"
                )));
            }
            got.extend_from_slice(&buf[..n]);
            if let Some(end) = got.iter().position(|b| *b == b'\n') {
                if end + 1 != got.len() {
                    return Err(Error::Malformed(format!(
                        "{line}: more than one line came back"
                    )));
                }
                got.truncate(end);
                if got.last() == Some(&b'\r') {
                    got.pop();
                }
                return String::from_utf8(got)
                    .map(Some)
                    .map_err(|_| Error::Malformed(format!("{line}: the answer is not text")));
            }
            if got.len() > MAX_REPLY {
                return Err(Error::Malformed(format!(
                    "{line}: the answer ran past {MAX_REPLY} bytes with no line end"
                )));
            }
        }
    }

    fn query(&mut self, line: &str) -> Result<String, Error> {
        Ok(self.exchange(line, true)?.unwrap_or_default())
    }

    /// Send one line that has no answer, then check the error queue when the
    /// settings ask for it. For a driver built on this one ([`crate::meter`]).
    pub(crate) fn send_line(&mut self, line: &str) -> Result<(), Error> {
        self.exchange(line, false)?;
        self.errors(line)
    }

    /// Send one query and return its answer, then check the error queue when the
    /// settings ask for it.
    pub(crate) fn ask_line(&mut self, line: &str) -> Result<String, Error> {
        let a = self.query(line)?;
        self.errors(line)?;
        Ok(a)
    }

    /// The instrument's error queue's first entry, as a failure.
    fn errors(&mut self, after: &str) -> Result<(), Error> {
        if !self.s.check_errors {
            return Ok(());
        }
        let r = self.query("SYST:ERR?")?;
        let code = r
            .split(',')
            .next()
            .and_then(|c| c.trim().parse::<i64>().ok())
            .ok_or_else(|| Error::Malformed(format!("SYST:ERR? answered \"{r}\"")))?;
        match code {
            0 => Ok(()),
            _ => Err(Error::Failed(format!(
                "after {after} the instrument reports {r}"
            ))),
        }
    }
}

/// An answer as a number: finite, and not SCPI's not-a-number (9.91E37).
pub fn number(line: &str, answer: &str) -> Result<f64, Error> {
    let t = answer.trim();
    match t.parse::<f64>() {
        Ok(v) if v.is_finite() && v.abs() < 9.9e37 => Ok(v),
        _ => Err(Error::Malformed(format!(
            "{line} answered \"{t}\", which is not a number"
        ))),
    }
}

/// A command's text with its arguments in place.
fn fill(text: &str, args: &Map<String, Value>) -> Result<String, Error> {
    let mut out = String::new();
    let mut rest = text;
    while let Some(i) = rest.find('{') {
        out.push_str(&rest[..i]);
        let after = &rest[i + 1..];
        let j = after.find('}').unwrap_or(after.len());
        let name = &after[..j];
        let v = args.get(name).unwrap_or(&Value::Null);
        let s = match v {
            Value::Bool(b) => if *b { "1" } else { "0" }.to_owned(),
            Value::Number(n) => match n.as_i64() {
                Some(i) => i.to_string(),
                None => n.as_f64().map(|f| f.to_string()).unwrap_or_default(),
            },
            Value::String(s) if plain_text(s) => s.clone(),
            Value::String(_) => {
                return Err(Error::BadCommand(format!(
                    "\"{name}\" may hold no line break or \";\""
                )))
            }
            _ => return Err(Error::BadCommand(format!("\"{name}\" has no value"))),
        };
        out.push_str(&s);
        rest = after.get(j + 1..).unwrap_or("");
    }
    out.push_str(rest);
    Ok(out)
}

impl Instrument for Scpi {
    fn driver(&self) -> &'static str {
        DRIVER
    }

    fn commands(&self) -> Vec<CommandSpec> {
        self.s.commands.iter().map(|c| c.spec.clone()).collect()
    }

    fn readings(&self) -> Vec<ReadingSpec> {
        self.s.readings.iter().map(|r| r.spec.clone()).collect()
    }

    fn action(&mut self, command: &str, args: &Map<String, Value>) -> Result<Value, Error> {
        let c = self
            .s
            .commands
            .iter()
            .find(|c| c.spec.name == command)
            .cloned()
            .ok_or_else(|| Error::BadCommand(format!("no command \"{command}\"")))?;
        let line = fill(&c.text, args)?;
        let answer = match c.reply {
            None => {
                self.exchange(&line, false)?;
                Value::Null
            }
            Some(ReplyKind::Text) => json!(self.query(&line)?),
            Some(ReplyKind::Number) => json!(number(&line, &self.query(&line)?)?),
        };
        self.errors(&line)?;
        Ok(answer)
    }

    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        let mut out = Vec::new();
        for r in self.s.readings.clone() {
            let a = self.query(&r.query)?;
            out.push((r.spec.name.clone(), number(&r.query, &a)?));
        }
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A lookup that hangs is given up after the timeout, its thread is reused by
    /// the next call, and a literal address needs no lookup.
    #[test]
    fn a_hanging_lookup_times_out_and_is_not_started_twice() {
        let starts = std::sync::Arc::new(std::sync::atomic::AtomicUsize::new(0));
        let mut pending = None;
        let hang = |n: std::sync::Arc<std::sync::atomic::AtomicUsize>| {
            move |_: String| {
                n.fetch_add(1, std::sync::atomic::Ordering::SeqCst);
                std::thread::sleep(Duration::from_millis(600));
                Ok(vec!["127.0.0.1:5025".parse().unwrap()])
            }
        };
        let t = Instant::now();
        let r = resolve(
            "slow.invalid:5025",
            Duration::from_millis(100),
            &mut pending,
            hang(starts.clone()),
        );
        assert!(matches!(r, Err(Error::Timeout(_))), "{r:?}");
        assert!(
            t.elapsed() < Duration::from_millis(400),
            "{:?}",
            t.elapsed()
        );
        assert!(pending.is_some());
        let r = resolve(
            "slow.invalid:5025",
            Duration::from_secs(5),
            &mut pending,
            hang(starts.clone()),
        );
        assert_eq!(r.unwrap(), "127.0.0.1:5025".parse::<SocketAddr>().unwrap());
        assert_eq!(
            starts.load(std::sync::atomic::Ordering::SeqCst),
            1,
            "one lookup"
        );
        let r = resolve("10.0.0.1:5025", Duration::from_millis(1), &mut None, |_| {
            panic!("a literal address is not looked up")
        });
        assert_eq!(r.unwrap(), "10.0.0.1:5025".parse::<SocketAddr>().unwrap());
    }

    #[test]
    fn arguments_take_their_places_and_no_second_command() {
        let mut a = Map::new();
        a.insert("c".into(), json!(25.5));
        a.insert("n".into(), json!(3));
        a.insert("on".into(), json!(true));
        a.insert("s".into(), json!("A;B"));
        assert_eq!(fill("T {c};N {n};O {on}", &a).unwrap(), "T 25.5;N 3;O 1");
        assert!(fill("S {s}", &a).is_err());
        assert_eq!(places("A {x} B {y}").unwrap(), ["x", "y"]);
        assert!(places("A {x").is_err());
    }

    #[test]
    fn numbers_are_finite_and_not_scpi_nan() {
        assert_eq!(number("q", "+2.512E+01\r").unwrap(), 25.12);
        for bad in ["abc", "9.91E37", "NaN", "inf", "", "1,2"] {
            assert!(
                matches!(number("q", bad), Err(Error::Malformed(_))),
                "{bad}"
            );
        }
    }
}
