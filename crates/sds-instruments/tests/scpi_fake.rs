//! The SCPI driver against a fake SCPI instrument on a local TCP port: a query, a
//! command, a timeout and malformed answers, the instrument's own error queue, and the
//! same driver at work in a bank. On Unix, the same driver over a serial line (a
//! pseudo-terminal pair).

use sds_instruments::list::{self, Entry};
use sds_instruments::scpi::{Scpi, ScpiSettings};
use sds_instruments::{Bank, Error, Hooks, Instrument};
use serde_json::{json, Map, Value};
use std::io::{BufRead, BufReader, Write};
use std::net::TcpListener;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// What the fake answers to one line, and whether an error is now queued.
fn answer(line: &str, error: &mut bool) -> Option<String> {
    match line {
        "*IDN?" => Some("FAKE,SCPI,0,1.0\n".into()),
        "MEAS:TEMP?" => Some("+2.512E+01\r\n".into()),
        "BAD?" => Some("twenty five\n".into()),
        "TWO?" => Some("1\n2\n".into()),
        "SLOW?" => None,
        "SYST:ERR?" => Some(if std::mem::take(error) {
            "-113,\"Undefined header\"\n".into()
        } else {
            "0,\"No error\"\n".into()
        }),
        "OOPS" => {
            *error = true;
            None
        }
        _ => None,
    }
}

/// A fake instrument: every line it was sent, and its address.
fn fake() -> (String, Arc<Mutex<Vec<String>>>) {
    let l = TcpListener::bind("127.0.0.1:0").unwrap();
    let addr = l.local_addr().unwrap().to_string();
    let heard = Arc::new(Mutex::new(Vec::new()));
    let h = heard.clone();
    std::thread::spawn(move || {
        for conn in l.incoming() {
            let Ok(conn) = conn else { return };
            let h = h.clone();
            std::thread::spawn(move || {
                let mut out = conn.try_clone().unwrap();
                let mut error = false;
                for line in BufReader::new(conn).lines() {
                    let Ok(line) = line else { return };
                    h.lock().unwrap().push(line.clone());
                    if let Some(a) = answer(&line, &mut error) {
                        let _ = out.write_all(a.as_bytes());
                    }
                }
            });
        }
    });
    (addr, heard)
}

fn entry(addr: &str, timeout_s: f64, check_errors: bool) -> Map<String, Value> {
    let v = json!({
        "name": "fake", "driver": "scpi", "timeout_s": timeout_s,
        "transport": {"tcp": addr}, "check_errors": check_errors,
        "readings": [{"name": "temperature_c", "unit": "degC", "query": "MEAS:TEMP?"}],
        "commands": [
            {"name": "identify", "query": "*IDN?"},
            {"name": "set", "send": "SOUR:TEMP {c}", "args": {"c": "number"}},
            {"name": "slow", "query": "SLOW?"},
            {"name": "bad", "query": "BAD?", "reply": "number"},
            {"name": "two", "query": "TWO?"},
            {"name": "oops", "send": "OOPS"}
        ]
    });
    v.as_object().unwrap().clone()
}

fn scpi(addr: &str, timeout_s: f64, check_errors: bool) -> Scpi {
    Scpi::new(
        ScpiSettings::from_entry(
            &entry(addr, timeout_s, check_errors),
            Duration::from_secs_f64(timeout_s),
        )
        .unwrap(),
    )
}

fn args(v: Value) -> Map<String, Value> {
    v.as_object().unwrap().clone()
}

#[test]
fn a_query_answers_its_line() {
    let (addr, _) = fake();
    let mut s = scpi(&addr, 1.0, false);
    assert_eq!(
        s.action("identify", &Map::new()).unwrap(),
        json!("FAKE,SCPI,0,1.0")
    );
    assert_eq!(s.read().unwrap(), vec![("temperature_c".to_owned(), 25.12)]);
}

#[test]
fn a_command_sends_its_line_with_its_arguments() {
    let (addr, heard) = fake();
    let mut s = scpi(&addr, 1.0, false);
    assert_eq!(
        s.action("set", &args(json!({"c": 30.5}))).unwrap(),
        Value::Null
    );
    // the command has no answer; the next query shows the order it arrived in
    s.action("identify", &Map::new()).unwrap();
    assert_eq!(*heard.lock().unwrap(), ["SOUR:TEMP 30.5", "*IDN?"]);
}

#[test]
fn a_query_with_no_answer_times_out_and_the_next_is_not_confused() {
    let (addr, _) = fake();
    let mut s = scpi(&addr, 0.3, false);
    let t = Instant::now();
    let e = s.action("slow", &Map::new()).unwrap_err();
    let took = t.elapsed();
    assert!(matches!(e, Error::Timeout(_)), "{e:?}");
    assert!(
        took >= Duration::from_millis(250) && took < Duration::from_secs(2),
        "{took:?}"
    );
    assert_eq!(
        s.action("identify", &Map::new()).unwrap(),
        json!("FAKE,SCPI,0,1.0")
    );
}

#[test]
fn a_malformed_answer_is_refused() {
    let (addr, _) = fake();
    let mut s = scpi(&addr, 1.0, false);
    let e = s.action("bad", &Map::new()).unwrap_err();
    assert!(matches!(e, Error::Malformed(_)), "{e:?}");
    let e = s.action("two", &Map::new()).unwrap_err();
    assert!(matches!(e, Error::Malformed(_)), "{e:?}");
    assert_eq!(
        s.action("identify", &Map::new()).unwrap(),
        json!("FAKE,SCPI,0,1.0")
    );
}

#[test]
fn an_error_the_instrument_reports_fails_the_command() {
    let (addr, _) = fake();
    let mut s = scpi(&addr, 1.0, true);
    s.action("set", &args(json!({"c": 1}))).unwrap();
    let e = s.action("oops", &Map::new()).unwrap_err();
    assert!(
        matches!(&e, Error::Failed(m) if m.contains("-113")),
        "{e:?}"
    );
}

#[test]
fn nobody_listening_is_an_io_error_within_the_timeout() {
    let addr = {
        let l = TcpListener::bind("127.0.0.1:0").unwrap();
        l.local_addr().unwrap().to_string()
    };
    let mut s = scpi(&addr, 0.5, false);
    let t = Instant::now();
    let e = s.read().unwrap_err();
    assert!(matches!(e, Error::Io(_) | Error::Timeout(_)), "{e:?}");
    assert!(t.elapsed() < Duration::from_secs(2));
}

#[test]
fn in_a_bank_the_driver_streams_and_answers_and_a_hang_times_out_only_its_caller() {
    let (addr, _) = fake();
    let mut members = entry(&addr, 0.3, false);
    members.insert("period_s".into(), json!(0.05));
    let entries =
        list::parse(&json!({"format": list::FORMAT, "instruments": [Value::Object(members)]}))
            .unwrap();
    let e: Entry = entries[0].clone();
    let bank = Bank::start(list::build_all(entries), Hooks::default());
    assert!(bank.has(&e.name));
    let until = Instant::now() + Duration::from_secs(5);
    loop {
        if let Some(s) = bank.latest("fake").unwrap() {
            assert_eq!(s.value("temperature_c"), Some(25.12), "{s:?}");
            break;
        }
        assert!(Instant::now() < until, "no sample");
        std::thread::sleep(Duration::from_millis(20));
    }
    assert_eq!(
        bank.action("fake", "identify", &json!({})).unwrap(),
        json!("FAKE,SCPI,0,1.0")
    );
    let t = Instant::now();
    assert!(matches!(
        bank.action("fake", "slow", &json!({})),
        Err(Error::Timeout(_))
    ));
    assert!(t.elapsed() < Duration::from_secs(2), "{:?}", t.elapsed());
    let e = bank
        .action("fake", "set", &json!({"c": "hot"}))
        .unwrap_err();
    assert_eq!(e.reason(), "bad_command", "{e:?}");
}

#[cfg(unix)]
#[test]
fn over_a_serial_line_a_query_and_a_command() {
    use serialport::{SerialPort, TTYPort};
    use std::io::Read;
    let (mut master, slave) = TTYPort::pair().expect("a pseudo-terminal pair");
    master.set_timeout(Duration::from_secs(2)).unwrap();
    let heard = Arc::new(Mutex::new(Vec::<String>::new()));
    let h = heard.clone();
    std::thread::spawn(move || {
        let mut line = Vec::new();
        let mut b = [0u8; 1];
        let mut error = false;
        while let Ok(1) = master.read(&mut b) {
            if b[0] == b'\n' {
                let text = String::from_utf8_lossy(&line).trim_end().to_owned();
                line.clear();
                h.lock().unwrap().push(text.clone());
                if let Some(a) = answer(&text, &mut error) {
                    let _ = master.write_all(a.as_bytes());
                }
            } else {
                line.push(b[0]);
            }
        }
    });
    let mut members = entry("unused:1", 1.0, false);
    members.insert(
        "transport".into(),
        json!({"serial": slave.name().unwrap_or_default(), "baud": 115200}),
    );
    let settings = ScpiSettings::from_entry(&members, Duration::from_secs(1)).unwrap();
    let port: Box<dyn SerialPort> = Box::new(slave);
    let mut s = Scpi::with_link(settings, Box::new(port));
    s.action("set", &args(json!({"c": 22}))).unwrap();
    assert_eq!(
        s.action("identify", &Map::new()).unwrap(),
        json!("FAKE,SCPI,0,1.0")
    );
    assert_eq!(s.read().unwrap()[0].1, 25.12);
    assert_eq!(heard.lock().unwrap()[0], "SOUR:TEMP 22");
}
