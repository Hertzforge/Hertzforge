//! The SCPI driver over USBTMC against a fake USBTMC instrument: the fake parses the
//! bulk-out messages as an instrument would and answers each request on bulk-in, in
//! one transfer or split over several transfers or several messages. Then a timeout
//! (the link clears the instrument), an answer under an earlier request's tag, and the
//! station list's `usb` transport.

use sds_instruments::scpi::{Link, Scpi, ScpiSettings, Transport};
use sds_instruments::usbtmc::{Pipes, UsbAddress, UsbtmcLink};
use sds_instruments::{list, Error, Instrument};
use serde_json::{json, Map, Value};
use std::collections::VecDeque;
use std::io;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const PACKET: usize = 64;

/// How the fake hands back an answer.
#[derive(Clone, Copy, PartialEq)]
enum Split {
    /// One transfer per request.
    Whole,
    /// Each transfer at most this many bytes: one message over several transfers.
    Transfers(usize),
    /// Each message at most this many bytes of the answer: several requests.
    Messages(usize),
}

#[derive(Default)]
struct State {
    /// Every line the instrument was sent.
    heard: Vec<String>,
    /// Answers waiting to be asked for.
    out: VecDeque<u8>,
    /// The request waiting on bulk-in: its tag and the most bytes it takes.
    request: Option<(u8, u32)>,
    /// What is still to come of the current transfer sequence.
    in_flight: VecDeque<Vec<u8>>,
    clears: usize,
    /// Answer the next request under this tag instead of the right one.
    wrong_tag: Option<u8>,
}

struct Fake {
    state: Arc<Mutex<State>>,
    split: Split,
}

fn answer(line: &str) -> Option<&'static str> {
    match line {
        "*IDN?" => Some("FAKE,USBTMC,0,1.0\n"),
        "MEAS:VOLT:DC?" => Some("+1.00002500E+00\n"),
        "LONG?" => Some(
            "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789ABCDEFGHIJ\
             KLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz\n",
        ),
        _ => None,
    }
}

impl Pipes for Fake {
    fn bulk_out(&mut self, bytes: &[u8], _timeout: Duration) -> io::Result<()> {
        let mut s = self.state.lock().unwrap();
        assert!(
            bytes.len() >= 12 && bytes.len().is_multiple_of(4),
            "a message is whole words"
        );
        assert_eq!(bytes[2], !bytes[1], "tag and inverse");
        assert_ne!(bytes[1], 0, "tag 0 is never used");
        let size = u32::from_le_bytes([bytes[4], bytes[5], bytes[6], bytes[7]]);
        match bytes[0] {
            1 => {
                assert_eq!(bytes[8] & 1, 1, "each line is one whole message");
                let text = std::str::from_utf8(&bytes[12..12 + size as usize]).unwrap();
                for line in text.lines() {
                    s.heard.push(line.to_owned());
                    if let Some(a) = answer(line) {
                        s.out.extend(a.bytes());
                    }
                }
            }
            2 => s.request = Some((bytes[1], size)),
            id => panic!("message id {id}"),
        }
        Ok(())
    }

    fn bulk_in(&mut self, max: usize, timeout: Duration) -> io::Result<Vec<u8>> {
        assert!(
            max.is_multiple_of(PACKET),
            "a bulk-in transfer is whole packets"
        );
        let mut s = self.state.lock().unwrap();
        if let Some(t) = s.in_flight.pop_front() {
            return Ok(t);
        }
        let Some((tag, most)) = s.request.take() else {
            drop(s);
            std::thread::sleep(timeout.min(Duration::from_millis(50)));
            return Err(io::Error::new(io::ErrorKind::TimedOut, "nothing asked"));
        };
        if s.out.is_empty() {
            drop(s);
            std::thread::sleep(timeout.min(Duration::from_millis(50)));
            return Err(io::Error::new(io::ErrorKind::TimedOut, "no answer"));
        }
        let cap = match self.split {
            Split::Messages(n) => n,
            _ => usize::MAX,
        }
        .min(most as usize);
        let n = s.out.len().min(cap);
        let data: Vec<u8> = s.out.drain(..n).collect();
        let eom = s.out.is_empty();
        let tag = s.wrong_tag.take().unwrap_or(tag);
        let mut m = vec![2, tag, !tag, 0];
        m.extend_from_slice(&(data.len() as u32).to_le_bytes());
        m.extend_from_slice(&[u8::from(eom), 0, 0, 0]);
        m.extend_from_slice(&data);
        while !m.len().is_multiple_of(4) {
            m.push(0);
        }
        match self.split {
            Split::Transfers(k) => {
                let mut chunks: VecDeque<Vec<u8>> = m.chunks(k).map(<[u8]>::to_vec).collect();
                let first = chunks.pop_front().unwrap();
                s.in_flight = chunks;
                Ok(first)
            }
            _ => Ok(m),
        }
    }

    fn packet_size(&self) -> usize {
        PACKET
    }

    fn clear(&mut self, _timeout: Duration) -> io::Result<()> {
        let mut s = self.state.lock().unwrap();
        s.clears += 1;
        s.out.clear();
        s.request = None;
        s.in_flight.clear();
        Ok(())
    }
}

fn entry() -> Map<String, Value> {
    json!({
        "name": "meter", "driver": "scpi", "timeout_s": 0.5,
        "transport": {"usb": "1234:5678"},
        "readings": [{"name": "dc_v", "unit": "V", "query": "MEAS:VOLT:DC?"}],
        "commands": [
            {"name": "identify", "query": "*IDN?"},
            {"name": "long", "query": "LONG?"},
            {"name": "silent", "query": "SILENT?"}
        ]
    })
    .as_object()
    .unwrap()
    .clone()
}

fn meter(split: Split) -> (Scpi, Arc<Mutex<State>>) {
    let state = Arc::new(Mutex::new(State::default()));
    let link = UsbtmcLink::new(Fake {
        state: state.clone(),
        split,
    });
    let s = ScpiSettings::from_entry(&entry(), Duration::from_millis(500)).unwrap();
    (Scpi::with_link(s, Box::new(link)), state)
}

#[test]
fn a_query_and_a_reading_over_usbtmc() {
    let (mut m, state) = meter(Split::Whole);
    assert_eq!(
        m.action("identify", &Map::new()).unwrap(),
        json!("FAKE,USBTMC,0,1.0")
    );
    assert_eq!(m.read().unwrap(), vec![("dc_v".to_owned(), 1.000025)]);
    assert_eq!(state.lock().unwrap().heard, ["*IDN?", "MEAS:VOLT:DC?"]);
}

#[test]
fn an_answer_split_over_transfers_or_messages_is_put_back_together() {
    let whole = answer("LONG?").unwrap().trim_end().to_owned();
    for split in [
        Split::Transfers(PACKET),
        Split::Transfers(5),
        Split::Messages(7),
        Split::Messages(1),
    ] {
        let (mut m, _) = meter(split);
        assert_eq!(m.action("long", &Map::new()).unwrap(), json!(whole));
        // and the next query is its own
        assert_eq!(
            m.action("identify", &Map::new()).unwrap(),
            json!("FAKE,USBTMC,0,1.0")
        );
    }
}

#[test]
fn no_answer_times_out_and_clears_the_instrument() {
    let (mut m, state) = meter(Split::Whole);
    let t = Instant::now();
    let e = m.action("silent", &Map::new()).unwrap_err();
    assert!(matches!(e, Error::Timeout(_)), "{e:?}");
    assert!(t.elapsed() < Duration::from_secs(2), "{:?}", t.elapsed());
    assert_eq!(state.lock().unwrap().clears, 1);
}

/// An answer under an earlier request's tag is refused, never taken for this one's,
/// and the instrument is cleared.
#[test]
fn an_answer_to_an_earlier_request_is_refused() {
    let state = Arc::new(Mutex::new(State::default()));
    let mut link = UsbtmcLink::new(Fake {
        state: state.clone(),
        split: Split::Whole,
    });
    let deadline = || Instant::now() + Duration::from_millis(300);
    link.send(b"*IDN?\n", deadline()).unwrap();
    state.lock().unwrap().wrong_tag = Some(1);
    let mut buf = [0u8; 256];
    let e = link.recv(&mut buf, deadline()).unwrap_err();
    assert_eq!(e.kind(), io::ErrorKind::InvalidData);
    assert!(e.to_string().contains("earlier request"), "{e}");
    assert_eq!(state.lock().unwrap().clears, 1);
    // after the clear the link works again
    link.send(b"*IDN?\n", deadline()).unwrap();
    let n = link.recv(&mut buf, deadline()).unwrap();
    assert_eq!(&buf[..n], b"FAKE,USBTMC,0,1.0\n");
}

/// Tags run 1 to 255 and wrap past 0.
#[test]
fn tags_wrap_without_zero() {
    let (mut m, _) = meter(Split::Whole);
    for _ in 0..300 {
        m.action("identify", &Map::new()).unwrap();
    }
}

#[test]
fn the_station_list_takes_a_usb_transport() {
    let s = ScpiSettings::from_entry(&entry(), Duration::from_secs(1)).unwrap();
    assert_eq!(
        s.transport,
        Transport::Usb {
            address: UsbAddress {
                vendor: 0x1234,
                product: 0x5678,
                serial: None
            }
        }
    );
    let mut e = entry();
    e.insert(
        "transport".into(),
        json!({"usb": "1234:5678:A1", "baud": 9}),
    );
    assert!(ScpiSettings::from_entry(&e, Duration::from_secs(1)).is_err());
    e.insert("transport".into(), json!({"usb": "not an address"}));
    let why = ScpiSettings::from_entry(&e, Duration::from_secs(1)).unwrap_err();
    assert!(why.contains("USB address"), "{why}");
    let l = list::parse(&json!({"format": list::FORMAT, "instruments": [Value::Object(entry())]}))
        .unwrap();
    assert_eq!(l[0].name, "meter");
}

/// With no such instrument on the bus, opening says so; nothing hangs.
#[test]
fn an_absent_instrument_is_an_io_error() {
    let s = ScpiSettings::from_entry(&entry(), Duration::from_millis(500)).unwrap();
    let mut m = Scpi::new(s);
    match m.action("identify", &Map::new()) {
        Err(Error::Io(why)) => assert!(why.contains("1234:5678"), "{why}"),
        other => panic!("{other:?}"),
    }
}

/// Read-only check against a real meter on USB: its identity and one DC volts
/// reading. Nothing is sourced; the meter is set to DC volts. Run with
/// `HERTZFORGE_USBTMC=VVVV:PPPP cargo test -p sds-instruments --test usbtmc_fake -- --ignored`.
#[test]
#[ignore = "hardware: a USBTMC meter named by HERTZFORGE_USBTMC"]
fn a_real_meter_answers_over_usb() {
    let address = std::env::var("HERTZFORGE_USBTMC").expect("HERTZFORGE_USBTMC=VVVV:PPPP");
    let mut e = entry();
    e.insert("transport".into(), json!({ "usb": address }));
    e.insert("timeout_s".into(), json!(5));
    let mut m = Scpi::new(ScpiSettings::from_entry(&e, Duration::from_secs(5)).unwrap());
    let idn = m.action("identify", &Map::new()).unwrap();
    println!("identity: {idn}");
    let v = m.read().unwrap();
    println!("reading: {v:?}");
    assert!(v[0].1.is_finite());
}
