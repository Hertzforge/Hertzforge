//! The emulated module through the protocol crate, over real sockets. The two were
//! written apart from the same guide, so what passes here is their agreement on it.

use hertzforge_hal_lanxi::{Emulator, EmulatorParams, Fault, Wire};
use hertzforge_lanxi_proto::{
    input_setup, Client, Decoder, Done, HttpError, InputChannel, Message, ModuleState, PtpMode,
    PtpSwitch, Quality, Recorder, Refusal, Timeouts, VoltScale,
};
use std::io::{ErrorKind, Read};
use std::net::TcpStream;
use std::sync::Arc;
use std::time::{Duration, Instant};

const WAIT: Duration = Duration::from_secs(5);

/// A volt level that says which input and which sample it is.
fn marked(input: u32, sample: u64, _rate: f64) -> f64 {
    f64::from(input) + (sample % 1000) as f64 * 1e-3
}

fn emulator(edit: impl Fn(&mut EmulatorParams)) -> (Emulator, Recorder) {
    let mut p = EmulatorParams {
        signal: Arc::new(marked),
        ..EmulatorParams::default()
    };
    edit(&mut p);
    let e = Emulator::start(p).unwrap();
    let t = Timeouts {
        connect: WAIT,
        answer: WAIT,
    };
    let r = Recorder::new(Client::new(e.addr(), t));
    (e, r)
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

/// Everything up to the start, with a connection to each input's stream.
fn ready(e: &Emulator, r: &Recorder, rate: u32, inputs: &[u32]) -> Vec<Listener> {
    let info = r.info().unwrap();
    assert_eq!(r.open(true), Ok(Done::Yes));
    assert_eq!(r.create(), Ok(Done::Yes));
    let inputs: Vec<_> = inputs.iter().map(|n| input(*n)).collect();
    let setup = input_setup(&r.default_inputs().unwrap(), &info, rate, &inputs).unwrap();
    assert_eq!(r.set_inputs(&setup), Ok(Done::Yes));
    let ports = r.stream_ports().unwrap();
    assert_eq!(ports.len(), inputs.len());
    ports.iter().map(|p| Listener::new(e, *p)).collect()
}

struct Listener {
    socket: TcpStream,
    decoder: Decoder,
}

impl Listener {
    fn new(e: &Emulator, port: u16) -> Self {
        let socket = TcpStream::connect((*e.addr().ip(), port)).unwrap();
        socket.set_read_timeout(Some(WAIT)).unwrap();
        Listener {
            socket,
            decoder: Decoder::new(),
        }
    }

    /// The next message, or `None` when the module closed the stream.
    fn next(&mut self) -> Option<Message> {
        let mut piece = [0; 4096];
        loop {
            if let Some(m) = self.decoder.next_message().unwrap() {
                return Some(m);
            }
            match self.socket.read(&mut piece) {
                Ok(0) => return None,
                Ok(n) => self.decoder.push(&piece[..n]),
                Err(e) if e.kind() == ErrorKind::ConnectionReset => return None,
                Err(e) => panic!("{e}"),
            }
        }
    }

    /// The first `n` samples in volts, and the signal id they came under.
    fn volts(&mut self, n: usize) -> (i16, Vec<f64>) {
        let mut out = Vec::new();
        let mut id = 0;
        while out.len() < n {
            if let Some(Message::SignalData { blocks, .. }) = self.next() {
                id = blocks[0].signal;
                let scale = VoltScale::resolve(self.decoder.signal(id), 10.0).unwrap();
                out.extend(blocks[0].counts.iter().map(|c| scale.volts(*c)));
            }
        }
        (id, out)
    }

    fn quality(&mut self) -> Quality {
        let until = Instant::now() + Duration::from_secs(10);
        loop {
            assert!(Instant::now() < until, "no quality message in 10 s");
            if let Message::DataQuality { signals, .. } = self.next().expect("the stream ended") {
                return signals[0].quality;
            }
        }
    }
}

#[test]
fn a_recording_from_open_to_close_carries_the_known_signal() {
    let (e, r) = emulator(|_| {});
    let mut streams = ready(&e, &r, 16_384, &[4, 2]);
    assert_eq!(r.start(), Ok(Done::Yes));
    assert_eq!(
        r.status().unwrap().module_state,
        ModuleState::RecorderRecording
    );
    // The ports are in the order of the inputs on the module, not of the request.
    for (stream, input) in streams.iter_mut().zip([2, 4]) {
        let (id, volts) = stream.volts(2000);
        assert_eq!(id, 100 + input as i16);
        let info = stream.decoder.signal(id);
        assert_eq!(info.period.unwrap().rate_hz(), Some(16_384.0));
        for (k, v) in volts.iter().enumerate() {
            let want = marked(input, k as u64, 0.0);
            assert!(
                (v - want).abs() < 2e-6,
                "input {input} sample {k}: {v} for {want}"
            );
        }
    }
    assert_eq!(r.stop(), Ok(Done::Yes));
    assert_eq!(r.finish(), Ok(Done::Yes));
    assert_eq!(r.close(), Ok(Done::Yes));
    assert_eq!(r.status().unwrap().module_state, ModuleState::Idle);
}

#[test]
fn samples_come_at_the_sample_rate() {
    let (e, r) = emulator(|_| {});
    let mut streams = ready(&e, &r, 8_192, &[1]);
    assert_eq!(r.start(), Ok(Done::Yes));
    let began = Instant::now();
    streams[0].volts(4096);
    let took = began.elapsed().as_secs_f64();
    // Not early. Late is the machine's business.
    assert!(took > 0.45, "4096 samples at 8192 S/s in {took} s");
}

type Command = fn(&Recorder) -> Result<Done, HttpError>;

/// The states each command is for (pages 20 to 49). Every other pair is a 403 that
/// leaves the state as it was.
#[test]
fn a_command_in_a_state_it_is_not_for_is_forbidden() {
    let setup = |r: &Recorder| {
        input_setup(&r.default_inputs()?, &r.info()?, 16_384, &[input(1)])
            .map_err(|_| HttpError::Malformed("setup"))
    };
    let commands: [(&str, Command, &[&str]); 7] = [
        ("open", |r| r.open(true), &["Idle"]),
        ("close", |r| r.close(), &["RecorderOpened"]),
        ("create", |r| r.create(), &["RecorderOpened"]),
        ("cancel", |r| r.cancel(), &["RecorderConfiguring"]),
        ("finish", |r| r.finish(), &["RecorderStreaming"]),
        ("start", |r| r.start(), &["RecorderStreaming"]),
        ("stop", |r| r.stop(), &["RecorderRecording"]),
    ];
    let mut tried = 0;
    for state in [
        "Idle",
        "RecorderOpened",
        "RecorderConfiguring",
        "RecorderStreaming",
        "RecorderRecording",
    ] {
        let (e, r) = emulator(|_| {});
        let mut _streams = Vec::new();
        match state {
            "Idle" => {}
            "RecorderOpened" => assert_eq!(r.open(true), Ok(Done::Yes)),
            "RecorderConfiguring" => {
                assert_eq!(r.open(true), Ok(Done::Yes));
                assert_eq!(r.create(), Ok(Done::Yes));
            }
            _ => {
                _streams = ready(&e, &r, 16_384, &[1]);
                if state == "RecorderRecording" {
                    assert_eq!(r.start(), Ok(Done::Yes));
                }
            }
        }
        assert_eq!(e.state(), state);
        let forbidden = |name: &str, got: Result<(), HttpError>| {
            assert!(
                matches!(
                    got,
                    Err(HttpError::Refused {
                        status: 403,
                        refusal: Refusal::WrongState,
                        ..
                    })
                ),
                "{name} in {state}: {got:?}"
            );
            assert_eq!(e.state(), state, "after {name}");
        };
        for (name, send, valid) in &commands {
            if !valid.contains(&state) {
                forbidden(name, send(&r).map(|_| ()));
                tried += 1;
            }
        }
        if state != "RecorderConfiguring" {
            let body = setup(&r).unwrap();
            forbidden("set inputs", r.set_inputs(&body).map(|_| ()));
            tried += 1;
        }
        if !matches!(state, "RecorderStreaming" | "RecorderRecording") {
            forbidden("ports", r.stream_ports().map(|_| ()));
            tried += 1;
        }
    }
    assert_eq!(tried, 28 + 4 + 3);
}

#[test]
fn a_setup_the_module_cannot_do_is_a_bad_request() {
    let (_e, r) = emulator(|_| {});
    assert_eq!(r.open(true), Ok(Done::Yes));
    assert_eq!(r.create(), Ok(Done::Yes));
    let good = input_setup(
        &r.default_inputs().unwrap(),
        &r.info().unwrap(),
        16_384,
        &[input(1)],
    )
    .unwrap();
    let edits: [(&str, &str); 5] = [
        ("range", "3 Vpeak"),
        ("filter", "1 Hz"),
        ("bandwidth", "102.4 kHz"),
        ("destinations", "sd"),
        ("channel", "9"),
    ];
    for (member, value) in edits {
        let mut bad = good.clone();
        bad["channels"][0][member] = value.into();
        let e = r.set_inputs(&bad).unwrap_err();
        assert!(
            matches!(e, HttpError::Refused { status: 400, .. }),
            "{member}: {e:?}"
        );
    }
    let mut mixed = good.clone();
    mixed["channels"][3]["bandwidth"] = "3.2 kHz".into();
    let e = r.set_inputs(&mixed).unwrap_err().to_string();
    assert!(e.contains("different bandwidths"), "{e}");
    assert_eq!(r.set_inputs(&good), Ok(Done::Yes));
}

#[test]
fn a_start_before_every_stream_is_connected_is_refused() {
    let (e, r) = emulator(|_| {});
    let mut streams = ready(&e, &r, 16_384, &[1, 2]);
    // Take a new port list with only the first of them connected.
    drop(streams.pop());
    assert_eq!(r.finish(), Ok(Done::Yes));
    assert_eq!(r.create(), Ok(Done::Yes));
    let setup = input_setup(
        &r.default_inputs().unwrap(),
        &r.info().unwrap(),
        16_384,
        &[input(1), input(2)],
    )
    .unwrap();
    assert_eq!(r.set_inputs(&setup), Ok(Done::Yes));
    let ports = r.stream_ports().unwrap();
    let _one = Listener::new(&e, ports[0]);
    let why = r.start().unwrap_err().to_string();
    assert!(
        why.contains("the stream of input 2 is not connected"),
        "{why}"
    );
}

#[test]
fn a_second_client_of_a_stream_is_turned_away() {
    let (e, r) = emulator(|_| {});
    let mut streams = ready(&e, &r, 16_384, &[1]);
    let port = r.stream_ports().unwrap()[0];
    // The first has to be taken before the second comes.
    std::thread::sleep(Duration::from_millis(50));
    let mut second = Listener::new(&e, port);
    assert_eq!(second.next(), None);
    assert_eq!(e.refused_clients(), 1);
    assert_eq!(r.start(), Ok(Done::Yes));
    assert_eq!(streams[0].volts(10).1.len(), 256);
}

#[test]
fn a_client_that_falls_behind_is_told_it_lost_samples() {
    // Faster than any module. The sockets' own buffers fill before the module's does, and
    // how much they hold is the system's: megabytes on Linux.
    let rate = 1 << 19;
    let (e, r) = emulator(|p| p.sample_rates = vec![rate]);
    let mut streams = ready(&e, &r, rate, &[1]);
    assert_eq!(r.start(), Ok(Done::Yes));
    streams[0].volts(rate as usize / 2);
    assert_eq!(e.overruns(), 0, "a client that keeps up loses nothing");
    let began = Instant::now();
    while e.overruns() == 0 {
        assert!(
            began.elapsed() < Duration::from_secs(60),
            "nothing was lost"
        );
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(streams[0].quality().overrun());
}

#[test]
fn each_stream_fault_is_what_it_says() {
    let (e, r) = emulator(|_| {});
    let mut streams = ready(&e, &r, 16_384, &[1, 2, 3, 4]);
    assert_eq!(r.start(), Ok(Done::Yes));
    for s in &mut streams {
        s.volts(256);
    }
    e.inject(Fault::Overrun(1));
    assert!(streams[0].quality().overrun());
    e.inject(Fault::Quality(1, 8));
    assert!(streams[0].quality().invalid());

    e.inject(Fault::DropStream(2));
    while streams[1].next().is_some() {}

    e.inject(Fault::Garbage(3));
    let garbage = loop {
        match streams[2].decoder.next_message() {
            Ok(Some(_)) => {}
            Ok(None) => {
                let mut piece = [0; 4096];
                let n = streams[2].socket.read(&mut piece).unwrap();
                assert!(n > 0);
                streams[2].decoder.push(&piece[..n]);
            }
            Err(e) => break e.to_string(),
        }
    };
    assert!(garbage.contains("de ad"), "{garbage}");

    e.inject(Fault::StallStream(4));
    streams[3]
        .socket
        .set_read_timeout(Some(Duration::from_millis(300)))
        .unwrap();
    let stalled = loop {
        let mut piece = [0; 4096];
        match streams[3].socket.read(&mut piece) {
            Ok(n) => assert!(n > 0, "a stall is not a close"),
            Err(e) => break e.kind(),
        }
    };
    assert!(
        matches!(stalled, ErrorKind::WouldBlock | ErrorKind::TimedOut),
        "{stalled:?}"
    );
}

#[test]
fn a_signal_past_full_scale_is_clipped_and_says_so() {
    let (e, r) = emulator(|p| p.signal = Arc::new(|_, k, _| if k < 512 { 1.0 } else { 20.0 }));
    let mut streams = ready(&e, &r, 16_384, &[1]);
    assert_eq!(r.start(), Ok(Done::Yes));
    assert!(streams[0].quality().clipped());
    let (_, volts) = streams[0].volts(1);
    assert!((volts[0] - 11.885).abs() < 1e-3, "{}", volts[0]);
}

#[test]
fn slow_answers_run_out_the_clients_time() {
    let (e, _) = emulator(|_| {});
    let t = Timeouts {
        connect: WAIT,
        answer: Duration::from_millis(100),
    };
    let r = Recorder::new(Client::new(e.addr(), t));
    e.inject(Fault::SlowAnswers(Duration::from_millis(400)));
    assert_eq!(r.info(), Err(HttpError::Timeout));
}

#[test]
fn an_accepted_command_is_done_later() {
    let (e, r) = emulator(|_| {});
    e.inject(Fault::AcceptOnly(Duration::from_millis(200)));
    assert_eq!(r.open(true), Ok(Done::Pending));
    assert_eq!(r.status().unwrap().module_state, ModuleState::Idle);
    assert!(r.create().is_err());
    std::thread::sleep(Duration::from_millis(250));
    assert_eq!(
        r.status().unwrap().module_state,
        ModuleState::RecorderOpened
    );
    assert_eq!(r.create(), Ok(Done::Pending));
}

#[test]
fn a_module_with_outputs_says_so_and_gives_none() {
    let (e, r) = emulator(|p| p.outputs = 2);
    assert_eq!(r.info().unwrap().number_of_output_channels, 2);
    let t = Timeouts {
        connect: WAIT,
        answer: WAIT,
    };
    let refused = Client::new(e.addr(), t).request("PUT", "/rest/rec/generator/prepare", b"{}");
    assert!(
        matches!(refused, Err(HttpError::Refused { status: 400, .. })),
        "{refused:?}"
    );
    assert!(e
        .commands()
        .contains(&"PUT /rest/rec/generator/prepare".to_string()));
}

/// The emulator holds a client to the guide's order: a master that goes before the others
/// leaves them behind.
#[test]
fn a_module_told_after_its_master_is_left_out() {
    let wire = Wire::default();
    let on = |_: usize| {
        emulator(|p| {
            p.wire = wire.clone();
            p.lock_after = Duration::ZERO;
            p.settle_after = Duration::ZERO;
        })
    };
    let (m, s) = (on(0), on(1));
    let mode = |preferred_master| PtpMode {
        domain: 9,
        preferred_master,
        switch: PtpSwitch::Ptp,
    };
    let word = |r: &Recorder| r.status().unwrap().ptp_status.unwrap();
    // Two masters, or none, give nobody a time to lock to.
    assert_eq!(m.1.set_sync_mode(Some(mode(true))), Ok(Done::Yes));
    assert_eq!(word(&m.1), "Locked");
    assert_eq!(s.1.set_sync_mode(Some(mode(true))), Ok(Done::Yes));
    assert_eq!(
        (word(&m.1), word(&s.1)),
        ("Settling".into(), "Settling".into())
    );
    assert_eq!(s.1.set_sync_mode(Some(mode(false))), Ok(Done::Yes));
    assert_eq!((word(&m.1), word(&s.1)), ("Locked".into(), "Locked".into()));
    for (_, r) in [&s, &m] {
        assert_eq!(r.open(false), Ok(Done::Yes));
        assert_eq!(r.create(), Ok(Done::Yes));
        let setup = input_setup(
            &r.default_inputs().unwrap(),
            &r.info().unwrap(),
            16_384,
            &[input(1)],
        );
        assert_eq!(r.set_inputs(&setup.unwrap()), Ok(Done::Yes));
        assert!(r.status().unwrap().settled());
    }
    assert_eq!(m.1.synchronize(), Ok(Done::Yes));
    assert_eq!(s.1.synchronize(), Ok(Done::Pending));
    assert!(m.1.status().unwrap().synchronized());
    assert!(
        !s.1.status().unwrap().synchronized(),
        "it missed the trigger"
    );
}
