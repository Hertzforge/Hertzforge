//! The commands against a listener on this machine that answers as the guide says a
//! module does (BE 1872-15, pages 15 to 49 and 90 to 94). Nothing here has been tried
//! on a module.

use hertzforge_lanxi_proto::rest::BANDWIDTHS;
use hertzforge_lanxi_proto::{
    input_setup, Client, Done, HttpError, InputChannel, ModuleInfo, ModuleState, PtpMode,
    PtpSwitch, Recorder, Refusal, SetupError, Timeouts,
};
use serde_json::{json, Value};
use std::io::{ErrorKind, Read, Write};
use std::net::{Ipv4Addr, SocketAddrV4, TcpListener, TcpStream};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

const TIMEOUTS: Timeouts = Timeouts {
    connect: Duration::from_secs(5),
    answer: Duration::from_secs(5),
};
const SHORT: Timeouts = Timeouts {
    connect: Duration::from_secs(5),
    answer: Duration::from_millis(300),
};

/// Take this many connections, answer each with `answer`, and return the requests as
/// they came.
fn module(
    timeouts: Timeouts,
    connections: usize,
    answer: impl Fn(usize, &mut TcpStream) + Send + 'static,
) -> (Client, JoinHandle<Vec<String>>) {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
    let addr = SocketAddrV4::new(Ipv4Addr::LOCALHOST, listener.local_addr().unwrap().port());
    let server = thread::spawn(move || {
        (0..connections)
            .map(|i| {
                let (mut socket, _) = listener.accept().unwrap();
                let request = read_request(&mut socket);
                answer(i, &mut socket);
                request
            })
            .collect()
    });
    (Client::new(addr, timeouts), server)
}

fn read_request(socket: &mut TcpStream) -> String {
    let mut got = String::new();
    let mut byte = [0; 1];
    let mut body_left = None;
    while body_left != Some(0) {
        socket.read_exact(&mut byte).unwrap();
        got.push(byte[0] as char);
        if let Some(n) = &mut body_left {
            *n -= 1;
        } else if got.ends_with("\r\n\r\n") {
            let length = got
                .lines()
                .find_map(|l| l.strip_prefix("Content-Length: "))
                .unwrap();
            body_left = Some(length.parse::<usize>().unwrap());
        }
    }
    got
}

fn http(status: &str, body: &str) -> String {
    format!(
        "HTTP/1.0 {status}\r\nConnection: close\r\nServer: Test\r\nContent-Length: {}\r\n\r\n{body}",
        body.len()
    )
}

/// One request answered with `text`.
fn once(text: String) -> Client {
    module(TIMEOUTS, 1, move |_, s| {
        s.write_all(text.as_bytes()).unwrap()
    })
    .0
}

/// A module with four inputs, as `module/info` gives it, with members this crate does
/// not know.
fn info_json() -> Value {
    json!({
        "license": "permanentLicense",
        "module": {
            "frontpanel": {"serial": 7},
            "serial": 100001,
            "type": {"model": "A", "number": "3160", "prefix": "", "variant": "042"},
            "version": {"firmware": "2.10.0.344", "hardware": "1.0.0.0"}
        },
        "moduleState": "Idle",
        "numberOfInputChannels": 4,
        "numberOfOutputChannels": 2,
        "supportedFilters": ["DC", "0.7 Hz", "7.0 Hz", "22.4 Hz"],
        "supportedRanges": ["10 Vpeak", "0.316 Vpeak", "31.6 Vpeak", "1 Vpeak", "5 Vrms"],
        "supportedSampleRates": [131072, 65536, 48000],
        "somethingNew": {"a": [1, 2]}
    })
}

fn info() -> ModuleInfo {
    serde_json::from_value(info_json()).unwrap()
}

/// The module's default setup: every input on, going to the card, with supplies on, so
/// that whatever is not switched off shows.
fn default_setup() -> Value {
    let channel = |n: u32| {
        json!({
            "bandwidth": "204.8 kHz", "bridgeExcOn": true, "ccld": true, "channel": n,
            "destinations": ["sd"], "enabled": true, "filter": "7.0 Hz", "floating": true,
            "madeUp": n, "name": format!("Channel {n}"), "polVolt": true,
            "range": "31.6 Vpeak",
            "transducer": {"sensitivity": 0.01, "serialNumber": 5, "unit": "m/s2"}
        })
    };
    json!({
        "channels": [channel(1), channel(2), channel(3), channel(4)],
        "canChannels": [{"channel": 1, "enabled": true, "destinations": ["sd"]}],
        "name": "Default setup", "recordingMode": "Single"
    })
}

fn input(channel: u32) -> InputChannel {
    InputChannel {
        channel,
        range: "10 Vpeak".into(),
        filter: "DC".into(),
        ccld: false,
        floating: false,
    }
}

#[test]
fn a_recording_sends_the_guides_commands_in_order() {
    let answers = [
        info_json().to_string(),
        String::new(),
        String::new(),
        default_setup().to_string(),
        String::new(),
        json!({"tcpPorts": [1536, 1540]}).to_string(),
        String::new(),
        json!({"moduleState": "RecorderRecording", "lastUpdateTag": 409, "fanStatus": {}})
            .to_string(),
        String::new(),
        String::new(),
        String::new(),
        String::new(),
    ];
    let count = answers.len();
    let (client, server) = module(TIMEOUTS, count, move |i, s| {
        s.write_all(http("200 OK", &answers[i]).as_bytes()).unwrap()
    });
    let r = Recorder::new(client);
    let info = r.info().unwrap();
    assert_eq!(r.open(true), Ok(Done::Yes));
    assert_eq!(r.create(), Ok(Done::Yes));
    let setup = input_setup(&r.default_inputs().unwrap(), &info, 131_072, &[input(2)]).unwrap();
    assert_eq!(r.set_inputs(&setup), Ok(Done::Yes));
    assert_eq!(r.stream_ports(), Ok(vec![1536, 1540]));
    assert_eq!(r.start(), Ok(Done::Yes));
    let status = r.status().unwrap();
    assert_eq!(status.module_state, ModuleState::RecorderRecording);
    assert_eq!((status.last_update_tag, status.input_status), (409, None));
    assert_eq!(r.stop(), Ok(Done::Yes));
    assert_eq!(r.finish(), Ok(Done::Yes));
    assert_eq!(r.close(), Ok(Done::Yes));
    assert_eq!(r.cancel(), Ok(Done::Yes));

    let requests = server.join().unwrap();
    let lines: Vec<_> = requests.iter().map(|r| r.lines().next().unwrap()).collect();
    assert_eq!(
        lines,
        [
            "GET /rest/rec/module/info HTTP/1.1",
            "PUT /rest/rec/open HTTP/1.1",
            "PUT /rest/rec/create HTTP/1.1",
            "GET /rest/rec/channels/input/default HTTP/1.1",
            "PUT /rest/rec/channels/input HTTP/1.1",
            "GET /rest/rec/destination/sockets HTTP/1.1",
            "POST /rest/rec/measurements HTTP/1.1",
            "GET /rest/rec/onchange HTTP/1.1",
            "PUT /rest/rec/measurements/stop HTTP/1.1",
            "PUT /rest/rec/finish HTTP/1.1",
            "PUT /rest/rec/close HTTP/1.1",
            "PUT /rest/rec/cancel HTTP/1.1",
        ]
    );
    let body = |i: usize| -> Value {
        serde_json::from_str(requests[i].split_once("\r\n\r\n").unwrap().1).unwrap()
    };
    assert_eq!(
        body(1),
        json!({"performTransducerDetection": false, "singleModule": true})
    );
    assert_eq!(body(4), setup);
    assert!(requests
        .iter()
        .all(|r| r.contains("\r\nHost: 127.0.0.1\r\n")));
}

#[test]
fn a_set_is_sent_the_guides_sync_commands() {
    let answers = [
        String::new(),
        String::new(),
        json!({"synchronization": {"mode": "ptp", "domain": 45, "preferredMaster": true,
                                   "triggerMaster": false, "UtcTaiOffset": 37}})
        .to_string(),
        String::new(),
        String::new(),
        String::new(),
        json!({"moduleState": "RecorderConfiguring", "lastUpdateTag": 2,
               "ptpStatus": "Locked", "inputStatus": "Settled"})
        .to_string(),
        // The guide's table calls ptpStatus an object (page 47).
        json!({"moduleState": "Idle", "lastUpdateTag": 3, "ptpStatus": {"a": 1}}).to_string(),
    ];
    let count = answers.len();
    let (client, server) = module(TIMEOUTS, count, move |i, s| {
        s.write_all(http("200 OK", &answers[i]).as_bytes()).unwrap()
    });
    let r = Recorder::new(client);
    let master = PtpMode {
        domain: 45,
        preferred_master: true,
        switch: PtpSwitch::Ptp,
    };
    let slave = PtpMode {
        preferred_master: false,
        switch: PtpSwitch::NonPtp,
        ..master
    };
    assert_eq!(r.set_sync_mode(Some(slave)), Ok(Done::Yes));
    assert_eq!(r.set_sync_mode(None), Ok(Done::Yes));
    let now = r.sync_mode().unwrap();
    // A switch it does not name is the default (page 54).
    assert!(now.uses_ptp() && now.is(master));
    assert!(!now.is(slave));
    assert!(!now.is(PtpMode {
        domain: 44,
        ..master
    }));
    assert!(!now.is(PtpMode {
        switch: PtpSwitch::NonPtp,
        ..master
    }));
    assert_eq!(r.open(false), Ok(Done::Yes));
    assert_eq!(r.synchronize(), Ok(Done::Yes));
    assert_eq!(r.start_streaming(), Ok(Done::Yes));
    let s = r.status().unwrap();
    assert!(s.locked() && s.settled() && !s.synchronized());
    let s = r.status().unwrap();
    assert_eq!((s.module_state, s.ptp_status), (ModuleState::Idle, None));

    let requests = server.join().unwrap();
    let lines: Vec<_> = requests.iter().map(|r| r.lines().next().unwrap()).collect();
    assert_eq!(
        lines[..6],
        [
            "PUT /rest/rec/syncmode HTTP/1.1",
            "PUT /rest/rec/syncmode HTTP/1.1",
            "GET /rest/rec/syncmode HTTP/1.1",
            "PUT /rest/rec/open HTTP/1.1",
            "PUT /rest/rec/synchronize HTTP/1.1",
            "PUT /rest/rec/startstreaming HTTP/1.1",
        ]
    );
    let body = |i: usize| -> Value {
        serde_json::from_str(requests[i].split_once("\r\n\r\n").unwrap().1).unwrap()
    };
    assert_eq!(
        body(0),
        json!({"synchronization": {"mode": "ptp", "domain": 45, "preferredMaster": false,
                                   "usegps": false, "switchmethod": "nonptp"}})
    );
    assert_eq!(body(1), json!({"synchronization": {"mode": "stand-alone"}}));
    assert_eq!(body(3)["singleModule"], json!(false));
}

#[test]
fn the_module_says_what_it_is_and_what_it_has() {
    let i = info();
    assert_eq!(i.module.kind.number, "3160");
    assert_eq!(i.module.serial, 100_001);
    assert_eq!(i.module.version.firmware, "2.10.0.344");
    assert_eq!(i.module_state, ModuleState::Idle);
    assert_eq!(
        (i.number_of_input_channels, i.number_of_output_channels),
        (4, 2)
    );
    assert_eq!(i.license.as_deref(), Some("permanentLicense"));
}

/// The guide says a module may leave members out (page 23). What it did not say it has
/// is refused, not assumed.
#[test]
fn a_list_the_module_does_not_send_is_empty() {
    let mut j = info_json();
    for gone in [
        "supportedSampleRates",
        "supportedRanges",
        "supportedFilters",
        "numberOfOutputChannels",
        "license",
    ] {
        j.as_object_mut().unwrap().remove(gone);
    }
    let i: ModuleInfo = serde_json::from_value(j).unwrap();
    assert_eq!(i.number_of_output_channels, 0);
    assert_eq!(i.range_for(0.1), None);
    assert!(matches!(
        input_setup(&default_setup(), &i, 131_072, &[input(1)]),
        Err(SetupError::Rate { .. })
    ));
}

#[test]
fn the_smallest_range_that_covers_the_volts_is_chosen() {
    let i = info();
    assert_eq!(i.range_for(0.3), Some(("0.316 Vpeak", 0.316)));
    assert_eq!(i.range_for(0.317), Some(("1 Vpeak", 1.0)));
    assert_eq!(i.range_for(10.0), Some(("10 Vpeak", 10.0)));
    assert_eq!(i.range_for(31.7), None);
    assert_eq!(i.range_for(f64::NAN), None);
}

#[test]
fn every_bandwidth_is_its_sample_rate_over_2_56() {
    for (rate, name) in BANDWIDTHS {
        let (number, unit) = name.split_once(' ').unwrap();
        let hz = number.parse::<f64>().unwrap() * if unit == "kHz" { 1000.0 } else { 1.0 };
        assert!((hz * 2.56 - f64::from(rate)).abs() < 1e-6, "{name}");
    }
}

#[test]
fn a_setup_streams_the_inputs_asked_for_in_volts_and_switches_the_rest_off() {
    let iepe = InputChannel {
        channel: 3,
        range: "1 Vpeak".into(),
        filter: "0.7 Hz".into(),
        ccld: true,
        floating: true,
    };
    let setup = input_setup(&default_setup(), &info(), 65_536, &[iepe, input(1)]).unwrap();
    let c = |n: usize| &setup["channels"][n - 1];
    for n in 1..=4 {
        assert_eq!(c(n)["enabled"], json!(n == 1 || n == 3), "input {n}");
        assert_eq!(c(n)["ccld"], json!(n == 3), "input {n}");
        assert_eq!(c(n)["bandwidth"], "25.6 kHz", "input {n}");
        assert_eq!(c(n)["destinations"], json!(["multiSocket"]), "input {n}");
        assert_eq!(c(n)["polVolt"], false, "input {n}");
        assert_eq!(c(n)["bridgeExcOn"], false, "input {n}");
        assert_eq!(c(n)["madeUp"], json!(n), "input {n}");
    }
    assert_eq!(
        (&c(3)["range"], &c(3)["filter"]),
        (&json!("1 Vpeak"), &json!("0.7 Hz"))
    );
    assert_eq!(
        (&c(1)["range"], &c(1)["filter"]),
        (&json!("10 Vpeak"), &json!("DC"))
    );
    assert_eq!(
        (&c(3)["floating"], &c(1)["floating"]),
        (&json!(true), &json!(false))
    );
    for n in [1, 3] {
        assert_eq!(c(n)["transducer"]["sensitivity"], 1);
        assert_eq!(c(n)["transducer"]["unit"], "V");
        assert_eq!(c(n)["transducer"]["serialNumber"], 5);
    }
    assert_eq!(setup["canChannels"][0]["enabled"], false);
    assert_eq!(setup["name"], "Default setup");
}

#[test]
fn a_module_without_a_bridge_is_not_sent_a_bridge_member() {
    let mut d = default_setup();
    d.as_object_mut().unwrap().remove("canChannels");
    for c in d["channels"].as_array_mut().unwrap() {
        c.as_object_mut().unwrap().remove("bridgeExcOn");
    }
    let setup = input_setup(&d, &info(), 131_072, &[input(1)]).unwrap();
    assert_eq!(setup["channels"][0].get("bridgeExcOn"), None);
    assert_eq!(setup.get("canChannels"), None);
}

#[test]
fn a_setup_the_module_cannot_do_is_refused_and_says_what_it_has() {
    let with = |edit: fn(&mut InputChannel)| {
        let mut c = input(2);
        edit(&mut c);
        vec![c]
    };
    let cases: Vec<(u32, Vec<InputChannel>, &str)> = vec![
        (131_072, vec![], "no LAN-XI input is enabled"),
        (
            51_200,
            vec![input(1)],
            "at 51200 S/s; it has [131072, 65536, 48000]",
        ),
        // The module has it and the guide has no bandwidth for it.
        (48_000, vec![input(1)], "does not sample at 48000 S/s"),
        // The guide has it and this module does not.
        (32_768, vec![input(1)], "does not sample at 32768 S/s"),
        (131_072, vec![input(0)], "no input 0; it has 4"),
        (131_072, vec![input(5)], "no input 5; it has 4"),
        (131_072, vec![input(2), input(2)], "input 2 is set twice"),
        (
            131_072,
            with(|c| c.range = "3 Vpeak".into()),
            "input 2 has no range \"3 Vpeak\"",
        ),
        (
            131_072,
            with(|c| c.filter = "1 Hz".into()),
            "input 2 has no filter \"1 Hz\"",
        ),
    ];
    for (rate, inputs, says) in cases {
        let e = input_setup(&default_setup(), &info(), rate, &inputs)
            .expect_err(says)
            .to_string();
        assert!(e.contains(says), "wanted {says:?}, got {e:?}");
    }
}

#[test]
fn a_default_setup_that_does_not_cover_the_inputs_is_refused() {
    let mut missing = default_setup();
    missing["channels"].as_array_mut().unwrap().remove(1);
    let mut twice = default_setup();
    twice["channels"][0]["channel"] = json!(2);
    let mut bare = default_setup();
    bare["channels"][1]
        .as_object_mut()
        .unwrap()
        .remove("transducer");
    let mut unnumbered = default_setup();
    unnumbered["channels"][3]
        .as_object_mut()
        .unwrap()
        .remove("channel");
    for (d, says) in [
        (missing, "no entry for every input"),
        (twice, "no entry for every input"),
        (bare, "no transducer"),
        (unnumbered, "no channel number"),
        (json!({}), "no channels"),
        (json!({"channels": [1]}), "no channels"),
        (json!([]), "no channels"),
    ] {
        let e = input_setup(&d, &info(), 131_072, &[input(2)])
            .expect_err(says)
            .to_string();
        assert!(e.contains(says), "wanted {says:?}, got {e:?}");
    }
}

#[test]
fn each_return_code_is_its_own_refusal_with_the_modules_words() {
    for (status, refusal) in [
        (400, Refusal::BadRequest),
        (401, Refusal::StateOrLicense),
        (403, Refusal::WrongState),
        (404, Refusal::NoSuchCommand),
        (405, Refusal::NoSuchCommand),
        (500, Refusal::ModuleFault),
        (503, Refusal::TooManyConnections),
        (302, Refusal::Other),
        (204, Refusal::Other),
    ] {
        let client = once(http(&format!("{status} Reason"), " not now \r\n"));
        let e = Recorder::new(client).start().unwrap_err();
        assert_eq!(
            e,
            HttpError::Refused {
                status,
                refusal,
                message: "not now".into()
            }
        );
        assert!(e.to_string().ends_with("It said: not now"), "{e}");
    }
}

#[test]
fn accepted_is_not_done() {
    let client = once(http("202 Accepted", ""));
    assert_eq!(Recorder::new(client).start(), Ok(Done::Pending));
}

/// Both ways of being slow: nothing at all, and a byte at a time, each one inside any
/// limit on a single read.
#[test]
fn a_slow_answer_ends_at_the_timeout() {
    let slow: [fn(&mut TcpStream); 2] = [
        |_| thread::sleep(Duration::from_millis(1500)),
        |s| {
            for b in http("200 OK", &"x".repeat(60)).bytes() {
                if s.write_all(&[b]).is_err() {
                    return;
                }
                thread::sleep(Duration::from_millis(20));
            }
        },
    ];
    for (which, answer) in slow.into_iter().enumerate() {
        let (client, _server) = module(SHORT, 1, move |_, s| answer(s));
        let began = Instant::now();
        let got = Recorder::new(client).stop();
        let took = began.elapsed();
        assert_eq!(got, Err(HttpError::Timeout), "case {which}");
        assert!(took >= SHORT.answer, "case {which} took {took:?}");
        assert!(
            took < Duration::from_millis(1200),
            "case {which} took {took:?}"
        );
    }
}

#[test]
fn an_answer_cut_short_is_not_an_answer() {
    let whole = http("200 OK", r#"{"tcpPorts": [1536]}"#);
    for cut in [0, 5, 40, whole.len() - 1] {
        let client = once(whole[..cut].into());
        assert_eq!(
            Recorder::new(client).stream_ports(),
            Err(HttpError::Closed),
            "cut at {cut}"
        );
    }
}

#[test]
fn an_answer_with_no_length_runs_to_the_end_of_the_connection() {
    let client = once("HTTP/1.0 200 OK\r\n\r\n{\"tcpPorts\": [1536]}".into());
    assert_eq!(Recorder::new(client).stream_ports(), Ok(vec![1536]));
}

#[test]
fn an_answer_that_is_not_the_guides_is_refused() {
    let head = |h: &str| format!("HTTP/1.0 200 OK\r\n{h}\r\n\r\n{{}}");
    for (text, says) in [
        ("SSH-2.0-something\r\n\r\n".into(), "it is not HTTP"),
        (head("Transfer-Encoding: chunked"), "a transfer encoding"),
        (head("Content-Length: -1"), "its content length"),
        (head("Content-Length: 99999999999"), "its content length"),
        (
            head("Content-Length: 2\r\nContent-Length: 3"),
            "its content length",
        ),
        (http("200 OK", "{}"), "its JSON is not"),
        (
            http("200 OK", r#"{"tcpPorts": [70000]}"#),
            "its JSON is not",
        ),
        (
            http("200 OK", r#"{"tcpPorts": [1536, 0]}"#),
            "a stream port of 0",
        ),
    ] {
        let e = Recorder::new(once(text)).stream_ports().unwrap_err();
        assert!(matches!(e, HttpError::Malformed(_)), "{says}: {e:?}");
        assert!(e.to_string().contains(says), "wanted {says:?}, got {e}");
    }
}

#[test]
fn a_head_or_a_body_without_end_is_refused() {
    for (start, says) in [
        ("HTTP/1.0 200 OK\r\nX: ", "its head does not end"),
        ("HTTP/1.0 200 OK\r\n\r\n", "its body is too long"),
    ] {
        let (client, _server) = module(TIMEOUTS, 1, move |_, s| {
            let _ = s.write_all(start.as_bytes());
            while s.write_all(&[b'y'; 4096]).is_ok() {}
        });
        assert_eq!(
            Recorder::new(client).stream_ports(),
            Err(HttpError::Malformed(says))
        );
    }
}

#[test]
fn no_module_at_the_address_is_said_apart_from_a_lost_answer() {
    let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
    let port = listener.local_addr().unwrap().port();
    drop(listener);
    let client = Client::new(SocketAddrV4::new(Ipv4Addr::LOCALHOST, port), TIMEOUTS);
    assert_eq!(
        Recorder::new(client).info(),
        Err(HttpError::Connect(ErrorKind::ConnectionRefused))
    );
}
