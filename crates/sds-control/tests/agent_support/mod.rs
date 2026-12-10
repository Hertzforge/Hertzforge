//! The agent box's side, for the tests of the agent listener (docs/agent-seat.md):
//! a certificate of its own, the station pinned by its certificate's fingerprint,
//! and `sds/1` over a WebSocket on TLS 1.3.

#![allow(dead_code)]

use futures_util::{SinkExt, StreamExt};
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::pki_types::{CertificateDer, PrivateKeyDer, PrivatePkcs8KeyDer, ServerName, UnixTime};
use rustls::{DigitallySignedStruct, SignatureScheme};
use sds_control::agent_seat;
use sds_control::seat_setting as seat;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::net::TcpStream;
use tokio_tungstenite::tungstenite::Message;

const WAIT: Duration = Duration::from_secs(5);

/// A certificate and its key, made here.
pub struct Identity {
    pub cert: CertificateDer<'static>,
    pub key: Vec<u8>,
    pub fingerprint: String,
}

pub fn identity(name: &str) -> Identity {
    let made = rcgen::generate_simple_self_signed(vec![name.to_owned()]).unwrap();
    let cert = made.cert.der().clone();
    Identity {
        fingerprint: seat::fingerprint(cert.as_ref()),
        cert,
        key: made.key_pair.serialize_der(),
    }
}

/// The agent box's check of the station: its certificate's fingerprint, pinned.
#[derive(Debug)]
struct Pinned {
    fingerprint: String,
    provider: Arc<rustls::crypto::CryptoProvider>,
}

impl ServerCertVerifier for Pinned {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        _intermediates: &[CertificateDer<'_>],
        _server_name: &ServerName<'_>,
        _ocsp: &[u8],
        _now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        if seat::fingerprint(end_entity.as_ref()) == self.fingerprint {
            Ok(ServerCertVerified::assertion())
        } else {
            Err(rustls::Error::General(
                "not the station's certificate".into(),
            ))
        }
    }
    fn verify_tls12_signature(
        &self,
        _m: &[u8],
        _c: &CertificateDer<'_>,
        _d: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        Err(rustls::Error::General("TLS 1.2".into()))
    }
    fn verify_tls13_signature(
        &self,
        m: &[u8],
        c: &CertificateDer<'_>,
        d: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(
            m,
            c,
            d,
            &self.provider.signature_verification_algorithms,
        )
    }
    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.provider
            .signature_verification_algorithms
            .supported_schemes()
    }
}

pub type AgentWs = tokio_tungstenite::WebSocketStream<tokio_rustls::client::TlsStream<TcpStream>>;

/// Connect as an agent box to the station whose certificate has the fingerprint
/// `station`: TLS 1.3, `me` as the client certificate (or none). The WebSocket and
/// the first frame, or why not.
pub async fn connect(
    station: &str,
    port: u16,
    me: Option<&Identity>,
) -> Result<(AgentWs, Value), String> {
    let provider = agent_seat::provider();
    let builder = rustls::ClientConfig::builder_with_provider(provider.clone())
        .with_protocol_versions(&[&rustls::version::TLS13])
        .unwrap()
        .dangerous()
        .with_custom_certificate_verifier(Arc::new(Pinned {
            fingerprint: station.to_owned(),
            provider,
        }));
    let config = match me {
        Some(id) => builder
            .with_client_auth_cert(
                vec![id.cert.clone()],
                PrivateKeyDer::Pkcs8(PrivatePkcs8KeyDer::from(id.key.clone())),
            )
            .unwrap(),
        None => builder.with_no_client_auth(),
    };
    let tcp = TcpStream::connect(("127.0.0.1", port))
        .await
        .map_err(|e| format!("tcp: {e}"))?;
    let tls = tokio_rustls::TlsConnector::from(Arc::new(config))
        .connect(ServerName::try_from("hertzforge-station").unwrap(), tcp)
        .await
        .map_err(|e| format!("tls: {e}"))?;
    let (mut ws, _) = tokio::time::timeout(
        WAIT,
        tokio_tungstenite::client_async("wss://hertzforge-station/", tls),
    )
    .await
    .map_err(|_| "ws: no answer".to_string())?
    .map_err(|e| format!("ws: {e}"))?;
    match tokio::time::timeout(WAIT, ws.next()).await {
        Ok(Some(Ok(Message::Text(t)))) => Ok((ws, serde_json::from_str(&t).unwrap())),
        other => Err(format!("no hello: {other:?}")),
    }
}

/// Requests over an agent connection, and the events it was sent.
pub struct AgentCalls {
    ws: AgentWs,
    next_id: i64,
    pub events: Vec<Value>,
    /// The calls send params off the description on purpose (a walk of every
    /// method with the same params): only their answers are checked.
    pub off_description: bool,
}

impl AgentCalls {
    pub fn new(ws: AgentWs) -> AgentCalls {
        AgentCalls {
            ws,
            next_id: 1,
            events: Vec::new(),
            off_description: false,
        }
    }

    /// Send `method` and read until its response, within `wait`; `None` when none
    /// came (or the service closed the connection).
    pub async fn call(&mut self, method: &str, params: Value, wait: Duration) -> Option<Value> {
        let id = self.next_id;
        self.next_id += 1;
        let req = json!({"type": "request", "id": id, "method": method, "params": params.clone()});
        self.ws.send(Message::Text(req.to_string())).await.ok()?;
        let deadline = Instant::now() + wait;
        loop {
            let left = deadline.saturating_duration_since(Instant::now());
            let msg = tokio::time::timeout(left, self.ws.next())
                .await
                .ok()??
                .ok()?;
            if let Message::Text(t) = msg {
                let v: Value = serde_json::from_str(&t).unwrap();
                if v["type"] == "response" && v["id"] == id {
                    // Checked against the protocol description, as a person's are.
                    crate::support::traffic::assert_described_with(
                        method,
                        &params,
                        &v,
                        !self.off_description,
                    );
                    return Some(v);
                }
                if v["type"] == "event" {
                    self.events.push(v);
                }
            }
        }
    }
}
