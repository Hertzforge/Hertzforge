//! The agent listener and the watch on the station's seat setting
//! (docs/agent-seat.md; schema/PROTOCOL.md, "Agent Listener").
//!
//! People reach the service on the loopback listener, unchanged. Agent clients reach
//! it only here: a second listener that exists only while the seat setting is on,
//! speaking the same `sds/1` over TLS 1.3, with a client certificate required and
//! accepted only if its SHA-256 fingerprint is installed. It may bind an address
//! that is not loopback (the agent runs on a computer of its own).
//!
//! [`spawn`] reads the setting every [`POLL`] on a task of its own, off every run's
//! path. A change takes effect at once: the listener binds, rebinds on a new address
//! or closes; an agent connection whose client is no longer installed as it was
//! (removed, its name or ceiling changed, or the seat off) is dropped.

use crate::agent_client::AgentClient;
use crate::seat_setting::{self as seat, SeatLive, SeatPaths, SeatSummary};
use crate::server::Service;
use rustls::client::danger::HandshakeSignatureValid;
use rustls::crypto::{ring, CryptoProvider, WebPkiSupportedAlgorithms};
use rustls::pki_types::{pem::PemObject, CertificateDer, PrivateKeyDer, UnixTime};
use rustls::server::danger::{ClientCertVerified, ClientCertVerifier};
use rustls::{DigitallySignedStruct, DistinguishedName, SignatureScheme};
use std::net::SocketAddr;
use std::sync::Arc;
use std::time::Duration;
use tokio::net::TcpListener;
use tokio::sync::watch;
use tokio::task::JoinHandle;

/// How often the setting is read.
pub const POLL: Duration = Duration::from_secs(2);
/// How long a connection has to finish its TLS handshake.
pub const HANDSHAKE: Duration = Duration::from_secs(10);
/// How many connections may be in their TLS handshake at once; one more is closed
/// at once, so idle sockets cannot hold the listener's handshakes.
pub const MAX_HANDSHAKES: usize = 16;
/// How many of those one peer address may hold, so one machine cannot take them
/// all.
pub const MAX_HANDSHAKES_PER_PEER: usize = 4;
/// At most one line in this long for connections refused because the caps are
/// full; the line says how many were refused since the one before.
pub const REFUSAL_LOG_EVERY: Duration = Duration::from_secs(5);

/// The places for pending handshakes: `total` in all, `per_peer` for each
/// address (an IPv4 address and its IPv6-mapped form are one).
struct Gate {
    total: usize,
    per_peer: usize,
    held: std::sync::Mutex<(usize, std::collections::HashMap<std::net::IpAddr, usize>)>,
}

/// A place held by a pending handshake, given back when dropped.
struct Ticket {
    gate: Arc<Gate>,
    ip: std::net::IpAddr,
}

/// Why a connection was given no place.
#[derive(Debug, PartialEq, Eq)]
enum Full {
    Total,
    Peer,
}

impl Gate {
    fn new(total: usize, per_peer: usize) -> Arc<Gate> {
        Arc::new(Gate {
            total,
            per_peer,
            held: Default::default(),
        })
    }

    fn admit(self: &Arc<Self>, ip: std::net::IpAddr) -> Result<Ticket, Full> {
        let ip = ip.to_canonical();
        let mut held = self.held.lock().unwrap_or_else(|p| p.into_inner());
        let (all, by) = &mut *held;
        let mine = by.get(&ip).copied().unwrap_or(0);
        if mine >= self.per_peer {
            return Err(Full::Peer);
        }
        if *all >= self.total {
            return Err(Full::Total);
        }
        *all += 1;
        by.insert(ip, mine + 1);
        Ok(Ticket {
            gate: self.clone(),
            ip,
        })
    }
}

impl Drop for Ticket {
    fn drop(&mut self) {
        let mut held = self.gate.held.lock().unwrap_or_else(|p| p.into_inner());
        let (all, by) = &mut *held;
        *all -= 1;
        if let Some(n) = by.get_mut(&self.ip) {
            *n -= 1;
            if *n == 0 {
                by.remove(&self.ip);
            }
        }
    }
}

/// A log line at most once in `every`: [`Quiet::note`] says whether to write one
/// now, and how many it held back since the last.
struct Quiet {
    every: Duration,
    last: Option<std::time::Instant>,
    held_back: u64,
}

impl Quiet {
    fn new(every: Duration) -> Quiet {
        Quiet {
            every,
            last: None,
            held_back: 0,
        }
    }

    fn note(&mut self, now: std::time::Instant) -> Option<u64> {
        match self.last {
            Some(last) if now.duration_since(last) < self.every => {
                self.held_back += 1;
                None
            }
            _ => {
                self.last = Some(now);
                Some(std::mem::take(&mut self.held_back))
            }
        }
    }
}

/// The ring provider, the only one this service uses. rustls marks it deprecated
/// because ring has no post-quantum key exchange; the provider that has one builds
/// a C library this service does not take on. The key exchange is classical
/// (X25519 and the NIST curves), as docs/agent-seat.md says.
#[allow(deprecated)]
pub fn provider() -> Arc<CryptoProvider> {
    Arc::new(ring::default_provider())
}

/// Whether the seat as it is now still admits `agent` as it was admitted: on, and
/// the same certificate installed under the same name and ceiling.
pub fn admits(summary: &SeatSummary, agent: &AgentClient) -> bool {
    summary
        .client(&agent.fingerprint)
        .is_some_and(|c| c.name == agent.name && c.ceiling == agent.ceiling.number())
}

/// The client certificate check: any certificate whose fingerprint the setting
/// installed, as the setting is at the handshake; nothing else. The handshake's
/// signature is checked against the certificate's key as TLS 1.3 requires.
#[derive(Debug)]
struct Installed {
    seat: watch::Receiver<Arc<SeatSummary>>,
    algorithms: WebPkiSupportedAlgorithms,
}

impl ClientCertVerifier for Installed {
    fn root_hint_subjects(&self) -> &[DistinguishedName] {
        &[]
    }

    fn verify_client_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        _intermediates: &[CertificateDer<'_>],
        _now: UnixTime,
    ) -> Result<ClientCertVerified, rustls::Error> {
        let fp = seat::fingerprint(end_entity.as_ref());
        if self.seat.borrow().client(&fp).is_some() {
            Ok(ClientCertVerified::assertion())
        } else {
            Err(rustls::Error::InvalidCertificate(
                rustls::CertificateError::ApplicationVerificationFailure,
            ))
        }
    }

    fn verify_tls12_signature(
        &self,
        _message: &[u8],
        _cert: &CertificateDer<'_>,
        _dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        // The listener speaks TLS 1.3 alone.
        Err(rustls::Error::PeerIncompatible(
            rustls::PeerIncompatible::Tls12NotOffered,
        ))
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(message, cert, dss, &self.algorithms)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.algorithms.supported_schemes()
    }

    fn client_auth_mandatory(&self) -> bool {
        true
    }
}

/// The listener's TLS: TLS 1.3 only, the station's certificate, a client
/// certificate required and checked by [`Installed`].
fn tls_config(
    paths: &SeatPaths,
    seat: watch::Receiver<Arc<SeatSummary>>,
) -> Result<Arc<rustls::ServerConfig>, String> {
    let cert = CertificateDer::from_pem_file(paths.cert()).map_err(|e| {
        format!(
            "the station certificate {} cannot be read ({e}); `sds-control seat enable` makes it",
            paths.cert().display()
        )
    })?;
    let key = PrivateKeyDer::from_pem_file(paths.key()).map_err(|e| {
        format!(
            "the station key {} cannot be read ({e}); it must be readable by the account that \
             runs the service",
            paths.key().display()
        )
    })?;
    let provider = provider();
    let verifier = Arc::new(Installed {
        seat,
        algorithms: provider.signature_verification_algorithms,
    });
    let config = rustls::ServerConfig::builder_with_provider(provider)
        .with_protocol_versions(&[&rustls::version::TLS13])
        .map_err(|e| format!("TLS 1.3 is not available: {e}"))?
        .with_client_cert_verifier(verifier)
        .with_single_cert(vec![cert], key)
        .map_err(|e| format!("the station certificate and key do not make a TLS identity: {e}"))?;
    Ok(Arc::new(config))
}

/// The agent listener's state, as the watch task keeps it.
struct Bound {
    addr: SocketAddr,
    task: JoinHandle<()>,
}

/// Watch the setting at `paths` every `poll` and keep the agent listener to it,
/// for `service`. `live` is the setting as every run's record reads it (the
/// service's `RecordOptions::seat`); it is kept up to date here. Each change is said
/// on standard error and as a `seat.setting` event.
pub fn spawn(
    paths: SeatPaths,
    live: SeatLive,
    service: Arc<Service>,
    poll: Duration,
) -> JoinHandle<()> {
    live.set_folder(paths.dir());
    tokio::spawn(async move {
        let (tx, _) = watch::channel(Arc::new(SeatSummary::default()));
        let mut last: Option<SeatSummary> = None;
        let mut bound: Option<Bound> = None;
        let mut last_error: Option<String> = None;
        // The setting is read on a thread of its own, every `poll`: never on the
        // blocking pool, which a hanging file system under a call's path checks
        // could fill. It ends when this task does.
        let (reads, mut read) = tokio::sync::mpsc::channel::<SeatSummary>(1);
        let (p, l) = (paths.clone(), live.clone());
        let reader = std::thread::Builder::new()
            .name("seat setting".into())
            .spawn(move || loop {
                l.refresh_identities();
                if reads
                    .blocking_send(SeatSummary::of(seat::read(&p)))
                    .is_err()
                {
                    return;
                }
                std::thread::sleep(poll);
            });
        if let Err(e) = reader {
            let why = format!("the setting could not be read: {e}");
            live.set(SeatSummary::off(Some(why.clone())));
            eprintln!("sds-control: {why}");
            return;
        }
        while let Some(summary) = read.recv().await {
            let changed = last.as_ref() != Some(&summary);
            if changed {
                live.set(summary.clone());
                tx.send_replace(Arc::new(summary.clone()));
                eprintln!("sds-control: {}", summary.words());
                service.seat_changed(&summary).await;
                last = Some(summary.clone());
            }
            let want = summary.listen.filter(|_| summary.enabled);
            if bound.as_ref().map(|b| b.addr) != want {
                if let Some(b) = bound.take() {
                    b.task.abort();
                    let _ = b.task.await;
                    eprintln!("sds-control: the agent listener on {} closed", b.addr);
                }
                if let Some(addr) = want {
                    match listen(&paths, addr, tx.subscribe(), service.clone()).await {
                        Ok((local, task)) => {
                            eprintln!(
                                "sds-control: agent listener on wss://{local}/ (TLS 1.3, \
                                 installed client certificates only)"
                            );
                            last_error = None;
                            bound = Some(Bound { addr, task });
                        }
                        Err(e) => {
                            if last_error.as_deref() != Some(e.as_str()) {
                                eprintln!("sds-control: the agent listener is not open: {e}");
                                last_error = Some(e);
                            }
                        }
                    }
                }
            }
        }
    })
}

async fn listen(
    paths: &SeatPaths,
    addr: SocketAddr,
    seat: watch::Receiver<Arc<SeatSummary>>,
    service: Arc<Service>,
) -> Result<(SocketAddr, JoinHandle<()>), String> {
    let config = tls_config(paths, seat.clone())?;
    let listener = TcpListener::bind(addr)
        .await
        .map_err(|e| format!("cannot listen on {addr}: {e}"))?;
    let local = listener
        .local_addr()
        .map_err(|e| format!("cannot read the bound address: {e}"))?;
    let acceptor = tokio_rustls::TlsAcceptor::from(config);
    let gate = Gate::new(MAX_HANDSHAKES, MAX_HANDSHAKES_PER_PEER);
    let mut quiet = Quiet::new(REFUSAL_LOG_EVERY);
    let task = tokio::spawn(async move {
        loop {
            let (tcp, peer) = match listener.accept().await {
                Ok(v) => v,
                Err(e) => {
                    // Out of file handles and the like: wait rather than spin.
                    eprintln!("sds-control: the agent listener could not accept: {e}");
                    tokio::time::sleep(Duration::from_millis(250)).await;
                    continue;
                }
            };
            let permit = match gate.admit(peer.ip()) {
                Ok(t) => t,
                Err(full) => {
                    drop(tcp);
                    if let Some(more) = quiet.note(std::time::Instant::now()) {
                        let why = match full {
                            Full::Total => format!("{MAX_HANDSHAKES} handshakes are pending"),
                            Full::Peer => format!(
                                "{MAX_HANDSHAKES_PER_PEER} handshakes from {} are pending",
                                peer.ip()
                            ),
                        };
                        let more = if more > 0 {
                            format!(" ({more} more refused for the caps since the last line)")
                        } else {
                            String::new()
                        };
                        eprintln!("sds-control: agent connection from {peer} refused: {why}{more}");
                    }
                    continue;
                }
            };
            let acceptor = acceptor.clone();
            let seat = seat.clone();
            let service = service.clone();
            tokio::spawn(async move {
                let shaken = tokio::time::timeout(HANDSHAKE, acceptor.accept(tcp)).await;
                drop(permit);
                let tls = match shaken {
                    Ok(Ok(tls)) => tls,
                    Ok(Err(e)) => {
                        eprintln!("sds-control: agent connection from {peer} refused: {e}");
                        return;
                    }
                    Err(_) => {
                        eprintln!(
                            "sds-control: agent connection from {peer} refused: no handshake"
                        );
                        return;
                    }
                };
                let fp = tls
                    .get_ref()
                    .1
                    .peer_certificates()
                    .and_then(|c| c.first())
                    .map(|c| seat::fingerprint(c.as_ref()));
                let agent = fp.and_then(|fp| {
                    seat.borrow()
                        .client(&fp)
                        .map(|c| AgentClient::installed(&c.name, &fp, c.ceiling))
                });
                let Some(agent) = agent else {
                    eprintln!("sds-control: agent connection from {peer} refused: not installed");
                    return;
                };
                if let Err(e) =
                    crate::server::agent_connection(tls, peer.to_string(), agent, seat, service)
                        .await
                {
                    eprintln!("sds-control: agent connection ended: {e}");
                }
            });
        }
    });
    Ok((local, task))
}

#[cfg(test)]
mod cap_tests {
    use super::*;
    use std::net::{IpAddr, Ipv4Addr, Ipv6Addr};

    fn ip(last: u8) -> IpAddr {
        IpAddr::V4(Ipv4Addr::new(10, 0, 0, last))
    }

    /// Four places for one address, sixteen in all, each given back when its
    /// ticket goes; an IPv4 address and its mapped IPv6 form share their four.
    #[test]
    fn the_gate_caps_each_peer_and_all_of_them() {
        let gate = Gate::new(MAX_HANDSHAKES, MAX_HANDSHAKES_PER_PEER);
        let mut one: Vec<Ticket> = (0..4).map(|_| gate.admit(ip(1)).unwrap()).collect();
        assert_eq!(gate.admit(ip(1)).err(), Some(Full::Peer));
        let mapped = IpAddr::V6(Ipv4Addr::new(10, 0, 0, 1).to_ipv6_mapped());
        assert_eq!(
            gate.admit(mapped).err(),
            Some(Full::Peer),
            "the mapped form is the same peer"
        );
        one.pop();
        one.push(gate.admit(ip(1)).expect("a place given back is free again"));
        let mut rest: Vec<Ticket> = Vec::new();
        for peer in 2..=4 {
            for _ in 0..4 {
                rest.push(gate.admit(ip(peer)).unwrap());
            }
        }
        assert_eq!(gate.admit(ip(5)).err(), Some(Full::Total), "sixteen in all");
        assert_eq!(
            gate.admit(IpAddr::V6(Ipv6Addr::LOCALHOST)).err(),
            Some(Full::Total)
        );
        assert_eq!(gate.admit(ip(1)).err(), Some(Full::Peer));
        drop(rest);
        drop(one);
        let all: Vec<Ticket> = (0..16)
            .map(|i| gate.admit(ip(10 + i / 4)).unwrap())
            .collect();
        assert_eq!(all.len(), 16);
        assert_eq!(gate.held.lock().unwrap().1.len(), 4);
        drop(all);
        assert_eq!(
            *gate.held.lock().unwrap(),
            (0, Default::default()),
            "all given back"
        );
    }

    /// One refusal line in each period; the next says how many were held back.
    #[test]
    fn refusal_lines_are_rate_limited() {
        let mut q = Quiet::new(Duration::from_secs(5));
        let t0 = std::time::Instant::now();
        assert_eq!(q.note(t0), Some(0));
        for i in 1..=99 {
            assert_eq!(q.note(t0 + Duration::from_millis(40 * i)), None);
        }
        assert_eq!(q.note(t0 + Duration::from_secs(5)), Some(99));
        assert_eq!(q.note(t0 + Duration::from_secs(6)), None);
        assert_eq!(q.note(t0 + Duration::from_secs(11)), Some(1));
    }
}
