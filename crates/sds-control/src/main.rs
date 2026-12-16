//! `sds-control [--host 127.0.0.1] [--port 8792] [--watch-stdin] [--analysis <url>]
//! [--simulate]`: serve the control protocol.
//!
//! With `--simulate` the service runs simulations only, so it can run beside the
//! service that holds the hardware: the simulator is its only station, and it never
//! scans for, selects or locks NI hardware; the client sets the simulator's speed
//! with the station; its data folder is `simulate` inside the data folder, so its
//! channel table and runs are its own; its port is 8793 unless one is given; and it
//! neither reads the station's agent seat setting nor serves the agent listener.
//!
//! The process does not end with a run live. Told to stop (Ctrl-C, SIGTERM or SIGHUP
//! on Unix; Ctrl-C, Ctrl-Break or a closed console on Windows; and with
//! `--watch-stdin` the end of its standard input) it shuts the service down
//! (`Service::shutdown`): a live run ends with its controlled stop, and only then does
//! the process exit. A killed process can leave an NI output holding its last sample,
//! so a parent that starts this service (the desktop app) stops it by closing the pipe
//! on its standard input, never by killing it, and the operating system closes that
//! pipe for the parent if the parent dies.
//!
//! `sds-control seat <command>` changes the station's agent seat setting instead
//! (`sds_control::seat_admin`, docs/agent-seat.md). While the setting is on, the
//! service also serves agent clients on the agent listener (`sds_control::agent_seat`).
//!
//! A sequence's confirm steps are the analysis service's recipes, asked of it on this
//! computer at `--analysis` (default `ws://127.0.0.1:8791/`;
//! `sds_control::confirm_recipes`).

use sds_control::confirm_recipes::{AnalysisRecipes, ANALYSIS_URL};
use sds_control::seat_setting::{SeatLive, SeatPaths};
use sds_control::{
    agent_seat, protocol, server, DEFAULT_HOST, DEFAULT_PORT, DEFAULT_SIMULATE_PORT,
    SIMULATE_DATA_DIR,
};
use std::io::{Read, Write};
use std::time::Duration;
use tokio::sync::oneshot;

const USAGE: &str = "usage: sds-control [--host <addr>] [--port <port>] [--watch-stdin]\n\
                         [--analysis <ws://127.0.0.1:port/>] [--simulate]\n\
       sds-control seat <command>   (the agent seat setting; sds-control seat --help)\n\
\n\
Serves the sds/1 control protocol over WebSocket (default ws://127.0.0.1:8792/), on\n\
loopback only. Runs closed-loop Random on the simulator or on NI-DAQmx hardware.\n\
\n\
Interrupted or terminated, it stops any live run with its controlled stop and exits\n\
once the run has ended. --watch-stdin does the same when standard input closes, for\n\
a parent process that starts the service: it closes the pipe to stop it, and the\n\
pipe closes by itself if the parent dies.\n\
\n\
While the station's agent seat setting is on, agent clients with an installed\n\
certificate are also served on the agent listener (TLS 1.3), at the address the\n\
setting names.\n\
\n\
A sequence's confirm steps run the analysis service's recipes, asked of it on this\n\
computer (--analysis, default ws://127.0.0.1:8791/).\n\
\n\
--simulate serves simulations only, beside the service that holds the hardware: the\n\
simulator is the only station, at a speed the client sets; the default port is 8793;\n\
the channel table and the runs are kept in the folder simulate inside the data\n\
folder; and the agent seat is not served.";

/// How long the last events have to reach the screens before the process ends.
const FLUSH: Duration = Duration::from_millis(300);

/// One line to standard error that cannot fail the process: once a parent has gone,
/// its end of a pipe may be closed, and `eprintln!` would panic.
fn say(line: &str) {
    let _ = writeln!(std::io::stderr(), "{line}");
}

struct Args {
    host: String,
    port: u16,
    watch_stdin: bool,
    analysis: String,
    simulate: bool,
}

/// The station's agent seat setting as this process watches it, read now and every
/// two seconds; every run's log names it at the start. A service in Simulate mode
/// has none: it reads no setting, sends no notifications and serves no agent
/// listener.
fn seat_of(simulate: bool) -> Option<SeatLive> {
    (!simulate).then(SeatLive::new)
}

fn parse_args() -> Result<Args, String> {
    read_args(std::env::args().skip(1))
}

fn read_args(mut args: impl Iterator<Item = String>) -> Result<Args, String> {
    let mut out = Args {
        host: DEFAULT_HOST.to_owned(),
        port: DEFAULT_PORT,
        watch_stdin: false,
        analysis: ANALYSIS_URL.to_owned(),
        simulate: false,
    };
    let mut port = None;
    while let Some(arg) = args.next() {
        let (flag, inline) = match arg.split_once('=') {
            Some((f, v)) => (f.to_owned(), Some(v.to_owned())),
            None => (arg.clone(), None),
        };
        let mut value = |name: &str| {
            inline
                .clone()
                .or_else(|| args.next())
                .ok_or_else(|| format!("{name} needs a value\n\n{USAGE}"))
        };
        match flag.as_str() {
            "--host" => out.host = value("--host")?,
            "--port" => {
                let v = value("--port")?;
                port = Some(
                    v.parse()
                        .map_err(|_| format!("--port {v} is not a port number\n\n{USAGE}"))?,
                );
            }
            "--watch-stdin" if inline.is_none() => out.watch_stdin = true,
            "--simulate" if inline.is_none() => out.simulate = true,
            "--analysis" => out.analysis = value("--analysis")?,
            "-h" | "--help" => {
                println!("{USAGE}");
                std::process::exit(0);
            }
            other => return Err(format!("unknown argument {other}\n\n{USAGE}")),
        }
    }
    // The mode's own port unless one was given, wherever on the line it was given.
    out.port = port.unwrap_or(if out.simulate {
        DEFAULT_SIMULATE_PORT
    } else {
        DEFAULT_PORT
    });
    Ok(out)
}

/// The end of standard input, read on a thread of its own: a blocking read behaves
/// the same on every platform, and a broken pipe counts as the end.
fn watch_stdin() -> std::io::Result<oneshot::Receiver<()>> {
    let (tx, rx) = oneshot::channel();
    std::thread::Builder::new()
        .name("stdin-watch".into())
        .spawn(move || {
            let mut stdin = std::io::stdin().lock();
            let mut buf = [0u8; 256];
            loop {
                match stdin.read(&mut buf) {
                    Ok(0) => break,
                    Ok(_) => {}
                    Err(e) if e.kind() == std::io::ErrorKind::Interrupted => {}
                    Err(_) => break,
                }
            }
            let _ = tx.send(());
        })?;
    Ok(rx)
}

/// The signals that ask the process to stop. Registered before the service serves,
/// so none of them can end it the default way.
#[cfg(unix)]
struct Signals {
    term: tokio::signal::unix::Signal,
    int: tokio::signal::unix::Signal,
    hup: tokio::signal::unix::Signal,
}

#[cfg(unix)]
impl Signals {
    fn new() -> std::io::Result<Signals> {
        use tokio::signal::unix::{signal, SignalKind};
        Ok(Signals {
            term: signal(SignalKind::terminate())?,
            int: signal(SignalKind::interrupt())?,
            hup: signal(SignalKind::hangup())?,
        })
    }

    async fn next(&mut self) -> &'static str {
        tokio::select! {
            _ = self.term.recv() => "terminated (SIGTERM)",
            _ = self.int.recv() => "interrupted (SIGINT)",
            _ = self.hup.recv() => "hung up (SIGHUP)",
        }
    }
}

#[cfg(windows)]
struct Signals {
    c: tokio::signal::windows::CtrlC,
    brk: tokio::signal::windows::CtrlBreak,
    close: tokio::signal::windows::CtrlClose,
}

#[cfg(windows)]
impl Signals {
    fn new() -> std::io::Result<Signals> {
        use tokio::signal::windows::{ctrl_break, ctrl_c, ctrl_close};
        Ok(Signals {
            c: ctrl_c()?,
            brk: ctrl_break()?,
            close: ctrl_close()?,
        })
    }

    async fn next(&mut self) -> &'static str {
        tokio::select! {
            _ = self.c.recv() => "interrupted (Ctrl-C)",
            _ = self.brk.recv() => "interrupted (Ctrl-Break)",
            _ = self.close.recv() => "its console closed",
        }
    }
}

#[tokio::main]
async fn main() {
    let argv: Vec<String> = std::env::args().collect();
    if argv.get(1).map(String::as_str) == Some("seat") {
        std::process::exit(sds_control::seat_admin::main(&argv[2..]));
    }
    let args = match parse_args() {
        Ok(v) => v,
        Err(e) => {
            eprintln!("{e}");
            std::process::exit(2);
        }
    };
    let (host, port) = (args.host, args.port);
    if let Err(e) = server::check_loopback(&host) {
        eprintln!("sds-control: {e}");
        std::process::exit(2);
    }
    let mut signals = match Signals::new() {
        Ok(s) => s,
        Err(e) => {
            eprintln!("sds-control: cannot handle the stop signals: {e}");
            std::process::exit(1);
        }
    };
    let stdin_closed = if args.watch_stdin {
        match watch_stdin() {
            Ok(rx) => Some(rx),
            Err(e) => {
                eprintln!("sds-control: cannot watch standard input: {e}");
                std::process::exit(1);
            }
        }
    } else {
        None
    };
    let listener = match tokio::net::TcpListener::bind((host.as_str(), port)).await {
        Ok(l) => l,
        Err(e) => {
            eprintln!("sds-control: cannot listen on {host}:{port}: {e}");
            std::process::exit(1);
        }
    };
    // Bound: check what the name resolved to as well as the name.
    let local = match listener.local_addr() {
        Ok(a) if a.ip().is_loopback() => a,
        Ok(a) => {
            eprintln!(
                "sds-control: {host} resolved to {a}, which is not a loopback address; refusing \
                 to serve"
            );
            std::process::exit(2);
        }
        Err(e) => {
            eprintln!("sds-control: cannot read the bound address: {e}");
            std::process::exit(1);
        }
    };
    say(&format!(
        "sds-control {} listening on ws://{local}/ (protocol {}){}",
        protocol::VERSION,
        protocol::PROTOCOL,
        if args.simulate {
            ", simulations only"
        } else {
            ""
        }
    ));
    let mut options = server::ServiceOptions {
        bind: format!("ws://{local}/"),
        // The service keeps its last channel table across restarts.
        keep_table: true,
        simulate: args.simulate,
        ..server::ServiceOptions::default()
    };
    let seat = seat_of(args.simulate);
    if let Some(seat) = &seat {
        options.record.seat = Some(seat.clone());
        // Notifications go to the channels the setting names, from a queue of their own.
        options.record.notify =
            sds_control::notify::Notifier::start(SeatPaths::system(), seat.clone());
    }
    if args.simulate {
        // A folder of its own: the table it keeps and the runs it writes never mix
        // with those of the service that holds the hardware.
        options.data_root = options.data_root.join(SIMULATE_DATA_DIR);
    }
    // Every hardware station this service builds reads its calibration records
    // and policy from the data folder (`calibration/`, `calibration_policy.json`).
    hertzforge_station::calibration::set_context(Some(
        hertzforge_station::calibration::CalibrationContext {
            data_root: options.data_root.clone(),
        },
    ));
    let service = server::Service::with_options(options);
    let confirm = match AnalysisRecipes::new(&args.analysis) {
        Ok(p) => std::sync::Arc::new(p),
        Err(e) => {
            say(&format!("sds-control: --analysis {e}"));
            std::process::exit(2);
        }
    };
    // The confirm provider, then the station's instruments, from the list in its
    // data folder (none without one); both stay set.
    match service.start_sequence_providers(confirm) {
        Ok(0) => {}
        Ok(n) => say(&format!("sds-control: {n} instrument(s) started")),
        Err(e) => say(&format!("sds-control: instruments: {e}")),
    }
    let _seat_watch = seat.map(|seat| {
        agent_seat::spawn(SeatPaths::system(), seat, service.clone(), agent_seat::POLL)
    });
    // The service goes on serving through the shutdown below, so every screen sees
    // the run end and keeps Stop and Abort.
    let mut serving = tokio::spawn(server::serve(listener, service.clone()));
    let stdin_end = async {
        match stdin_closed {
            Some(rx) => {
                let _ = rx.await;
            }
            None => std::future::pending::<()>().await,
        }
    };
    let why = tokio::select! {
        r = &mut serving => {
            match r {
                Ok(Err(e)) => say(&format!("sds-control: listener failed: {e}")),
                _ => say("sds-control: the listener ended"),
            }
            std::process::exit(1);
        }
        _ = stdin_end => "standard input closed",
        why = signals.next() => why,
    };
    say(&format!("sds-control: {why}; shutting down"));
    // Asked again, nothing changes: the run's controlled stop is already under way.
    tokio::spawn(async move {
        loop {
            let again = signals.next().await;
            say(&format!(
                "sds-control: {again} while shutting down; waiting for the run's controlled stop"
            ));
        }
    });
    match service.shutdown().await {
        Some(what) => say(&format!("sds-control: {what}")),
        None => say("sds-control: no run was live"),
    }
    tokio::time::sleep(FLUSH).await;
    say("sds-control: stopped");
}

#[cfg(test)]
mod tests {
    use super::*;

    fn read(line: &[&str]) -> Result<Args, String> {
        read_args(line.iter().map(|a| a.to_string()))
    }

    #[test]
    fn each_mode_has_its_own_port_unless_one_is_given() {
        let plain = read(&[]).ok().unwrap();
        assert!(!plain.simulate);
        assert_eq!(plain.port, 8792);
        let simulate = read(&["--simulate"]).ok().unwrap();
        assert!(simulate.simulate);
        assert_eq!(simulate.port, 8793);
        // A given port is kept, wherever on the line it is given.
        for line in [
            &["--simulate", "--port", "9000"][..],
            &["--port", "9000", "--simulate"],
            &["--port=9000", "--simulate", "--watch-stdin"],
        ] {
            let a = read(line).ok().unwrap();
            assert!(a.simulate, "{line:?}");
            assert_eq!(a.port, 9000, "{line:?}");
        }
        assert_eq!(read(&["--port", "0", "--simulate"]).ok().unwrap().port, 0);
        assert_eq!(read(&["--port", "9000"]).ok().unwrap().port, 9000);
    }

    #[test]
    fn simulate_mode_watches_no_agent_seat() {
        assert!(seat_of(true).is_none());
        assert!(seat_of(false).is_some());
    }

    #[test]
    fn simulate_is_a_flag_with_no_value() {
        let said = read(&["--simulate=1"]).err().unwrap();
        assert!(said.starts_with("unknown argument --simulate\n"), "{said}");
        let said = read(&["--simulated"]).err().unwrap();
        assert!(said.starts_with("unknown argument --simulated\n"), "{said}");
    }
}
