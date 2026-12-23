//! HTTP as a module speaks it: one connection for each request, closed after the
//! answer (pages 90 to 94).
//!
//! Every request has an end. The time allowed for an answer covers all of it, so a
//! module that sends one byte now and then cannot hold a caller past it. Nothing is
//! sent twice: after a timeout or a lost connection the module may have done what it
//! was asked, and only its state says so.

use std::fmt;
use std::io::{self, ErrorKind, Read, Write};
use std::net::{SocketAddrV4, TcpStream};
use std::time::{Duration, Instant};

/// The port of the module's commands. The guide's URLs name none, so it is HTTP's own.
pub const PORT: u16 = 80;
/// The longest head and body accepted. Not from the guide: ends for a damaged answer.
const MAX_HEAD: usize = 16 * 1024;
const MAX_BODY: usize = 1024 * 1024;
/// How much of a module's error text is kept, in characters.
const MAX_MESSAGE: usize = 500;

/// The longest a request may take.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Timeouts {
    pub connect: Duration,
    /// From the connection to the last byte of the answer.
    pub answer: Duration,
}

/// What the module's refusal means (pages 93 and 94).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Refusal {
    /// 400: bad JSON or a parameter it does not take.
    BadRequest,
    /// 401: not in this state, or not without a license.
    StateOrLicense,
    /// 403: not in this state.
    WrongState,
    /// 404 and 405: no such resource, or not with this method.
    NoSuchCommand,
    /// 500: a failure in the module's firmware.
    ModuleFault,
    /// 503: more than 10 connections to the module.
    TooManyConnections,
    /// A code the guide does not list.
    Other,
}

/// Why a request gave no answer to use.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum HttpError {
    /// No connection was made, so the module was not asked anything.
    Connect(ErrorKind),
    /// The time ran out after the connection was made. The module may have done it.
    Timeout,
    /// The connection ended before the answer did. The module may have done it.
    Closed,
    /// Any other failure of the connection. The module may have done it.
    Io(ErrorKind),
    /// The answer is not one this client reads.
    Malformed(&'static str),
    /// The module answered that it did not do it, with its own words.
    Refused {
        status: u16,
        refusal: Refusal,
        message: String,
    },
}

impl fmt::Display for HttpError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            HttpError::Connect(k) => write!(f, "no connection to the LAN-XI module: {k}"),
            HttpError::Timeout => write!(f, "the LAN-XI module did not answer in time"),
            HttpError::Closed => write!(f, "the LAN-XI module closed the connection mid-answer"),
            HttpError::Io(k) => write!(f, "the connection to the LAN-XI module failed: {k}"),
            HttpError::Malformed(what) => {
                write!(f, "the LAN-XI module's answer is not readable: {what}")
            }
            HttpError::Refused {
                status,
                refusal,
                message,
            } => {
                let why = match refusal {
                    Refusal::BadRequest => "the request is not one it takes",
                    Refusal::StateOrLicense => "its state or its license does not allow it",
                    Refusal::WrongState => "its state does not allow it",
                    Refusal::NoSuchCommand => "it has no such command",
                    Refusal::ModuleFault => "its firmware failed",
                    Refusal::TooManyConnections => "it has too many connections",
                    Refusal::Other => "it gave no reason this version knows",
                };
                write!(f, "the LAN-XI module refused ({status}): {why}")?;
                if !message.is_empty() {
                    write!(f, ". It said: {message}")?;
                }
                Ok(())
            }
        }
    }
}

impl std::error::Error for HttpError {}

/// An answer that is not a refusal.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Answer {
    /// 202: accepted, and not done yet (page 92). On 200 the module has already
    /// changed state.
    pub pending: bool,
    pub body: Vec<u8>,
}

/// A client of one module. The address is numbers, so no name is looked up, and IPv4,
/// since the module has not been verified with IPv6 (page 14).
#[derive(Debug, Clone, Copy)]
pub struct Client {
    addr: SocketAddrV4,
    timeouts: Timeouts,
}

impl Client {
    pub fn new(addr: SocketAddrV4, timeouts: Timeouts) -> Self {
        Client { addr, timeouts }
    }

    pub fn addr(&self) -> SocketAddrV4 {
        self.addr
    }

    /// Send one request and read its answer. `path` starts with `/`.
    pub fn request(
        &self,
        method: &'static str,
        path: &'static str,
        body: &[u8],
    ) -> Result<Answer, HttpError> {
        let mut socket = TcpStream::connect_timeout(&self.addr.into(), self.timeouts.connect)
            .map_err(|e| HttpError::Connect(e.kind()))?;
        let deadline = Instant::now() + self.timeouts.answer;
        // One write, so the head and a short body are not held apart by Nagle's
        // algorithm waiting on the module's acknowledgment.
        let mut request = format!(
            "{method} {path} HTTP/1.1\r\nHost: {}\r\nConnection: close\r\nContent-Length: {}\r\n",
            self.addr.ip(),
            body.len()
        );
        if !body.is_empty() {
            request.push_str("Content-Type: application/json\r\n");
        }
        request.push_str("\r\n");
        let request = [request.as_bytes(), body].concat();
        socket
            .set_write_timeout(Some(left(deadline)?))
            .and_then(|()| socket.write_all(&request))
            .map_err(lost)?;
        read_answer(&mut socket, deadline)
    }
}

fn left(deadline: Instant) -> Result<Duration, HttpError> {
    let d = deadline.saturating_duration_since(Instant::now());
    if d.is_zero() {
        return Err(HttpError::Timeout);
    }
    Ok(d)
}

fn lost(e: io::Error) -> HttpError {
    match e.kind() {
        // A socket's timeout is one or the other, by platform.
        ErrorKind::WouldBlock | ErrorKind::TimedOut => HttpError::Timeout,
        ErrorKind::ConnectionReset
        | ErrorKind::ConnectionAborted
        | ErrorKind::BrokenPipe
        | ErrorKind::UnexpectedEof => HttpError::Closed,
        k => HttpError::Io(k),
    }
}

/// Read what has come, waiting no longer than the deadline. 0 is the end.
fn read_some(
    socket: &mut TcpStream,
    buf: &mut Vec<u8>,
    deadline: Instant,
) -> Result<usize, HttpError> {
    let mut piece = [0; 4096];
    loop {
        let read = socket
            .set_read_timeout(Some(left(deadline)?))
            .and_then(|()| socket.read(&mut piece));
        match read {
            Ok(n) => {
                buf.extend_from_slice(&piece[..n]);
                return Ok(n);
            }
            Err(e) if e.kind() == ErrorKind::Interrupted => {}
            Err(e) => return Err(lost(e)),
        }
    }
}

fn read_answer(socket: &mut TcpStream, deadline: Instant) -> Result<Answer, HttpError> {
    let mut buf = Vec::new();
    let (status, head_len, body_len) = loop {
        if let Some(head) = parse_head(&buf)? {
            break head;
        }
        if buf.len() > MAX_HEAD {
            return Err(HttpError::Malformed("its head does not end"));
        }
        if read_some(socket, &mut buf, deadline)? == 0 {
            return Err(HttpError::Closed);
        }
    };
    let mut body = buf.split_off(head_len);
    // Without a length the body runs to the end of the connection, as HTTP/1.0 has it.
    while body_len.is_none_or(|n| body.len() < n) {
        if body.len() > MAX_BODY {
            return Err(HttpError::Malformed("its body is too long"));
        }
        if read_some(socket, &mut body, deadline)? == 0 {
            if body_len.is_some() {
                return Err(HttpError::Closed);
            }
            break;
        }
    }
    if let Some(n) = body_len {
        body.truncate(n);
    }
    let refusal = match status {
        200 | 202 => {
            return Ok(Answer {
                pending: status == 202,
                body,
            })
        }
        400 => Refusal::BadRequest,
        401 => Refusal::StateOrLicense,
        403 => Refusal::WrongState,
        404 | 405 => Refusal::NoSuchCommand,
        500 => Refusal::ModuleFault,
        503 => Refusal::TooManyConnections,
        _ => Refusal::Other,
    };
    let message = String::from_utf8_lossy(&body);
    Err(HttpError::Refused {
        status,
        refusal,
        message: message.trim().chars().take(MAX_MESSAGE).collect(),
    })
}

/// The status, the head's length and the stated body length, once the head is whole.
fn parse_head(buf: &[u8]) -> Result<Option<(u16, usize, Option<usize>)>, HttpError> {
    let mut headers = [httparse::EMPTY_HEADER; 64];
    let mut head = httparse::Response::new(&mut headers);
    let head_len = match head.parse(buf) {
        Ok(httparse::Status::Complete(n)) => n,
        Ok(httparse::Status::Partial) => return Ok(None),
        Err(_) => return Err(HttpError::Malformed("it is not HTTP")),
    };
    let mut body_len = None;
    for h in head.headers.iter() {
        if h.name.eq_ignore_ascii_case("transfer-encoding") {
            return Err(HttpError::Malformed("it has a transfer encoding"));
        }
        if h.name.eq_ignore_ascii_case("content-length") {
            let n = std::str::from_utf8(h.value)
                .ok()
                .and_then(|v| v.trim().parse::<usize>().ok())
                .filter(|n| *n <= MAX_BODY && body_len.is_none_or(|b| b == *n))
                .ok_or(HttpError::Malformed("its content length"))?;
            body_len = Some(n);
        }
    }
    let status = head.code.ok_or(HttpError::Malformed("it has no status"))?;
    Ok(Some((status, head_len, body_len)))
}
