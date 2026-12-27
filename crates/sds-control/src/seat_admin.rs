//! `sds-control seat ...`: the station-side admin command for the agent seat
//! setting (docs/agent-seat.md). It runs on the station, as the account that may
//! write the system configuration folder (root through `sudo` on macOS and Linux,
//! an administrator on Windows), and asks for the Hertzforge admin password at the
//! terminal with no echo. Each change is written whole (a temporary file and a
//! rename) and appended as one line to the audit file beside it. The password's
//! hash has a file of its own, root's alone ([`seat::PASSWORD`]).
//!
//! No protocol method reaches anything here.

use crate::notify::{self, Channel, Kind, Security};
use crate::seat_setting::{self as seat, InstalledClient, SeatPaths, Setting};
use serde_json::{json, Map, Value};
use std::net::SocketAddr;

pub const USAGE: &str = "usage: sds-control seat <command>\n\
\n\
Changes the station's agent seat setting. Run it on the station as an administrator\n\
(sudo on macOS and Linux). Every command but status asks for the Hertzforge admin\n\
password; set-password sets it the first time and changes it after.\n\
\n\
  status                                  show the setting and the station certificate\n\
  set-password                            set or change the Hertzforge admin password\n\
  enable [--listen <address:port>]        turn the agent seat on (default 127.0.0.1:8794)\n\
  disable                                 turn the agent seat off\n\
  set-ceiling <0-3>                       the highest seat level allowed at this site\n\
  add-client <name> <sha256 | cert.pem> [--ceiling <0-3>]\n\
                                          install an agent client's certificate\n\
  remove-client <name>                    remove an installed agent client\n\
  walk-away <on|off>                      allow or refuse walk-away hand-offs (a series\n\
                                          with no person present) at this site\n\
  add-notify <name> webhook [--header <name>] [--events <list>]\n\
                                          a JSON POST over HTTPS; asks for its URL, and\n\
                                          the header's value with --header (kept secret)\n\
  add-notify <name> email --host <host> --from <address> --to <address,...>\n\
             [--port <n>] [--security starttls|tls|none] [--user <account>] [--events <list>]\n\
                                          email over SMTP; asks for the account's password\n\
                                          with --user (kept secret)\n\
  remove-notify <name>                    remove a notification channel and its secrets\n\
  test-notify <name>                      send a test message and record whether it went;\n\
                                          walk-away needs a channel whose last test did\n\
\n\
--events lists alarm, run_end, hand_back and person (all four by default).";

/// What the command needs from the person at the terminal.
pub trait Console {
    /// A password, read with no echo.
    fn password(&mut self, prompt: &str) -> Result<String, String>;
    /// The OS account making the change, as the audit file names it.
    fn account(&self) -> String;
}

/// The terminal: the password read from it with no echo, always (no build reads it
/// from anywhere else).
pub struct Terminal;

impl Console for Terminal {
    fn password(&mut self, prompt: &str) -> Result<String, String> {
        rpassword::prompt_password(prompt)
            .map_err(|e| format!("the password could not be read at the terminal: {e}"))
    }

    fn account(&self) -> String {
        os_account()
    }
}

/// The OS account: the one that ran `sudo` and the one it runs as, or the logged-in
/// user.
pub fn os_account() -> String {
    let var = |k: &str| std::env::var(k).ok().filter(|v| !v.is_empty());
    let user = var("USER")
        .or_else(|| var("LOGNAME"))
        .or_else(|| var("USERNAME"));
    match (var("SUDO_USER"), user) {
        (Some(by), Some(user)) => format!("{by} (sudo as {user})"),
        (Some(by), None) => format!("{by} (sudo)"),
        (None, Some(user)) => match var("USERDOMAIN") {
            Some(d) if cfg!(windows) => format!("{d}\\{user}"),
            _ => user,
        },
        (None, None) => "an account that has no name".into(),
    }
}

/// Run `sds-control seat <args>`: the words to print, or why nothing changed.
pub fn run(
    paths: &SeatPaths,
    args: &[String],
    console: &mut dyn Console,
) -> Result<String, String> {
    let Some(command) = args.first() else {
        return Err(USAGE.into());
    };
    let rest = &args[1..];
    if command == "status" {
        no_more(rest, 0)?;
        return status(paths);
    }
    if matches!(command.as_str(), "-h" | "--help" | "help") {
        return Ok(USAGE.into());
    }
    let current = match seat::read(paths) {
        Ok(s) => s.unwrap_or_default(),
        Err(why) => {
            return Err(format!(
                "The setting there now is not honoured, so it is not changed: {why}. Fix the \
                 file or its folder (owner root, writable by nobody else), or remove it to \
                 start again."
            ))
        }
    };
    // Check the arguments before asking for anything.
    let change = Change::parse(command, rest)?;
    seat::check_folder(paths).map_err(|why| {
        format!(
            "The folder is not one the service would honour, so nothing is written there: \
             {why}. Fix it (owner root or Administrators, writable by nobody else)."
        )
    })?;
    let hash = seat::read_password(paths).map_err(|why| {
        format!(
            "The admin password file is not honoured, so nothing is changed: {why}. Fix it \
             (owner root, readable by nobody else), or remove it to set the password again."
        )
    })?;
    match hash.as_deref() {
        None if !matches!(change, Change::SetPassword) => {
            return Err(
                "There is no Hertzforge admin password yet. Set one first: sds-control seat \
                 set-password"
                    .into(),
            );
        }
        None => {}
        Some(hash) => {
            let given = console.password("Hertzforge admin password: ")?;
            if !seat::verify_password(hash, &given) {
                let _ = seat::append_audit(
                    paths,
                    &console.account(),
                    &format!("refused ({command}): wrong admin password"),
                );
                return Err("That is not the Hertzforge admin password; nothing changed.".into());
            }
        }
    }
    let change = match change {
        Change::AddNotify(channel) => return add_notify(paths, &current, channel, console),
        Change::RemoveNotify(name) => return remove_notify(paths, &current, &name, console),
        Change::TestNotify(name) => return test_notify(paths, &current, &name, console, TEST_WAIT),
        other => other,
    };
    if matches!(change, Change::SetPassword) {
        let new = new_password(console)?;
        let words = if hash.is_some() {
            "admin password changed"
        } else {
            "admin password set"
        };
        let account = console.account();
        seat::append_audit(paths, &account, words)
            .map_err(|e| format!("The audit file could not be written, so nothing changed: {e}"))?;
        if let Err(e) = seat::write_password(paths, &new) {
            let _ = seat::append_audit(paths, &account, &format!("not applied ({words}): {e}"));
            return Err(format!(
                "The admin password could not be written ({}): {e}",
                paths.password().display()
            ));
        }
        // The first password makes the setting file too (off), so status has one.
        if !paths.file().exists() {
            seat::write(paths, &current).map_err(|e| {
                format!(
                    "The setting could not be written ({}): {e}",
                    paths.file().display()
                )
            })?;
        }
        return Ok(format!("Changed: {words}."));
    }
    let mut next = current.clone();
    let words = change.apply(&mut next)?;
    if next == current {
        return Ok(format!("Nothing to change: {words}."));
    }
    let mut certificate = None;
    if next.enabled && !(paths.cert().exists() && paths.key().exists()) {
        certificate = Some(make_certificate(paths)?);
    }
    // The audit line first: a line for a change that failed to write says so after
    // it, and no change is ever written without its line.
    let account = console.account();
    seat::append_audit(paths, &account, &words)
        .map_err(|e| format!("The audit file could not be written, so nothing changed: {e}"))?;
    if let Err(e) = seat::write(paths, &next) {
        let _ = seat::append_audit(paths, &account, &format!("not applied ({words}): {e}"));
        return Err(format!(
            "The setting could not be written ({}): {e}",
            paths.file().display()
        ));
    }
    let mut out = format!("Changed: {words}.");
    if let Some(fp) = certificate {
        out.push_str(&format!(
            "\nMade the station certificate {}; its SHA-256 fingerprint, for the agent box:\n  {fp}",
            paths.cert().display()
        ));
    }
    Ok(out)
}

fn no_more(rest: &[String], n: usize) -> Result<(), String> {
    if rest.len() > n {
        return Err(format!("unexpected argument {}\n\n{USAGE}", rest[n]));
    }
    Ok(())
}

fn level_arg(text: &str) -> Result<u8, String> {
    match text.parse::<u8>() {
        Ok(n) if n <= seat::MAX_LEVEL => Ok(n),
        _ => Err(format!(
            "{text} is not a level from 0 to {}",
            seat::MAX_LEVEL
        )),
    }
}

enum Change {
    SetPassword,
    Enable(Option<SocketAddr>),
    Disable,
    SetCeiling(u8),
    AddClient {
        name: String,
        sha256: String,
        ceiling: u8,
    },
    RemoveClient(String),
    WalkAway(bool),
    AddNotify(Channel),
    RemoveNotify(String),
    TestNotify(String),
}

impl Change {
    fn parse(command: &str, rest: &[String]) -> Result<Change, String> {
        Ok(match command {
            "set-password" => {
                no_more(rest, 0)?;
                Change::SetPassword
            }
            "enable" => match rest {
                [] => Change::Enable(None),
                [flag, addr] if flag == "--listen" => {
                    Change::Enable(Some(addr.parse().map_err(|_| {
                        format!(
                            "--listen {addr} is not an address and port (such as 10.0.0.5:8794)"
                        )
                    })?))
                }
                _ => return Err(format!("enable takes [--listen <address:port>]\n\n{USAGE}")),
            },
            "disable" => {
                no_more(rest, 0)?;
                Change::Disable
            }
            "set-ceiling" => match rest {
                [n] => Change::SetCeiling(level_arg(n)?),
                _ => return Err(format!("set-ceiling takes one level\n\n{USAGE}")),
            },
            "add-client" => {
                let (name, cert, ceiling) = match rest {
                    [name, cert] => (name, cert, 0),
                    [name, cert, flag, n] if flag == "--ceiling" => (name, cert, level_arg(n)?),
                    _ => {
                        return Err(format!(
                        "add-client takes <name> <sha256 | cert.pem> [--ceiling <0-3>]\n\n{USAGE}"
                    ))
                    }
                };
                seat::check_name(name)?;
                Change::AddClient {
                    name: name.clone(),
                    sha256: client_fingerprint(cert)?,
                    ceiling,
                }
            }
            "remove-client" => match rest {
                [name] => Change::RemoveClient(name.clone()),
                _ => return Err(format!("remove-client takes one name\n\n{USAGE}")),
            },
            "walk-away" => match rest {
                [w] if w == "on" => Change::WalkAway(true),
                [w] if w == "off" => Change::WalkAway(false),
                _ => return Err(format!("walk-away takes on or off\n\n{USAGE}")),
            },
            "add-notify" => Change::AddNotify(notify_channel(rest)?),
            "remove-notify" => match rest {
                [name] => Change::RemoveNotify(name.clone()),
                _ => return Err(format!("remove-notify takes one name\n\n{USAGE}")),
            },
            "test-notify" => match rest {
                [name] => Change::TestNotify(name.clone()),
                _ => return Err(format!("test-notify takes one name\n\n{USAGE}")),
            },
            other => return Err(format!("unknown seat command {other}\n\n{USAGE}")),
        })
    }

    /// Make the change to `s`; the audit file's words for it.
    fn apply(self, s: &mut Setting) -> Result<String, String> {
        Ok(match self {
            // Made in `run`, into the password file, never into the setting.
            Change::SetPassword => return Err("set-password changes no setting".into()),
            Change::Enable(listen) => {
                s.enabled = true;
                if let Some(a) = listen {
                    s.listen = a;
                }
                format!("enabled, listening on {}", s.listen)
            }
            Change::Disable => {
                s.enabled = false;
                "disabled".into()
            }
            Change::SetCeiling(n) => {
                let was = s.site_ceiling;
                s.site_ceiling = n;
                format!("site ceiling {was} -> {n}")
            }
            Change::AddClient {
                name,
                sha256,
                ceiling,
            } => {
                if s.clients.iter().any(|c| c.name == name) {
                    return Err(format!("A client named \"{name}\" is installed already."));
                }
                if let Some(c) = s.clients.iter().find(|c| c.sha256 == sha256) {
                    return Err(format!(
                        "That certificate is installed already, as \"{}\".",
                        c.name
                    ));
                }
                let words = format!("client \"{name}\" added, ceiling {ceiling}, sha256 {sha256}");
                s.clients.push(InstalledClient {
                    name,
                    sha256,
                    ceiling,
                });
                words
            }
            Change::RemoveClient(name) => {
                let before = s.clients.len();
                s.clients.retain(|c| c.name != name);
                if s.clients.len() == before {
                    return Err(format!("No client named \"{name}\" is installed."));
                }
                format!("client \"{name}\" removed")
            }
            Change::WalkAway(on) => {
                s.walk_away = on;
                if on {
                    "walk-away allowed".into()
                } else {
                    "walk-away refused".into()
                }
            }
            // Made in `run`, with their secrets.
            Change::AddNotify(_) | Change::RemoveNotify(_) | Change::TestNotify(_) => {
                return Err("a notification change is made with its secrets".into())
            }
        })
    }
}

/// The channel `add-notify <name> <kind> ...` describes, its secrets still to ask.
fn notify_channel(rest: &[String]) -> Result<Channel, String> {
    let usage = || format!("add-notify takes <name> webhook|email and its options\n\n{USAGE}");
    let (name, kind, flags) = match rest {
        [name, kind, flags @ ..] => (name, kind.as_str(), flags),
        _ => return Err(usage()),
    };
    seat::check_name(name)?;
    let mut options: std::collections::BTreeMap<&str, &str> = Default::default();
    let mut i = 0;
    while i < flags.len() {
        let flag = flags[i].as_str();
        let known = match kind {
            "webhook" => &["--header", "--events"][..],
            "email" => &[
                "--host",
                "--port",
                "--security",
                "--from",
                "--to",
                "--user",
                "--events",
            ][..],
            _ => return Err(usage()),
        };
        let (Some(value), true) = (flags.get(i + 1), known.contains(&flag)) else {
            return Err(format!(
                "add-notify {kind}: {flag} is not one of its options\n\n{USAGE}"
            ));
        };
        if options.insert(flag, value.as_str()).is_some() {
            return Err(format!("add-notify: {flag} is given twice"));
        }
        i += 2;
    }
    let events = match options.get("--events") {
        Some(list) => notify::parse_events(
            Some(&Value::from(
                list.split(',')
                    .map(|e| Value::from(e.trim()))
                    .collect::<Vec<_>>(),
            )),
            name,
        )?,
        None => notify::parse_events(None, name)?,
    };
    let kind = if kind == "webhook" {
        let header = options.get("--header").map(|h| (*h).to_owned());
        if let Some(h) = &header {
            notify::check_header_name(h)?;
        }
        // The host comes from the URL, asked for after the password.
        Kind::Webhook {
            host: String::new(),
            header,
        }
    } else {
        let need = |k: &str| {
            options
                .get(k)
                .map(|v| (*v).to_owned())
                .ok_or_else(|| format!("add-notify email needs {k}\n\n{USAGE}"))
        };
        let security = match options.get("--security") {
            None => Security::StartTls,
            Some(s) => Security::from_name(s)
                .ok_or_else(|| format!("--security {s} is not starttls, tls or none"))?,
        };
        let host = need("--host")?;
        if security == Security::None && !notify::is_loopback_host(&host) {
            return Err(
                "A mail server without TLS (--security none) is allowed only on this computer \
                 (localhost); use starttls or tls."
                    .into(),
            );
        }
        let port = match options.get("--port") {
            None => security.default_port(),
            Some(p) => p
                .parse::<u16>()
                .ok()
                .filter(|p| *p > 0)
                .ok_or_else(|| format!("--port {p} is not a port"))?,
        };
        let from = need("--from")?;
        let to: Vec<String> = need("--to")?
            .split(',')
            .map(|t| t.trim().to_owned())
            .filter(|t| !t.is_empty())
            .collect();
        for a in std::iter::once(&from).chain(&to) {
            notify::check_address(a)?;
        }
        if to.is_empty() {
            return Err("--to names at least one address".into());
        }
        Kind::Email {
            host,
            port,
            security,
            from,
            to,
            user: options.get("--user").map(|u| (*u).to_owned()),
        }
    };
    Ok(Channel {
        name: name.clone(),
        kind,
        events,
        last_test: None,
    })
}

/// Write `next` with its audit line first (and the line saying so if it is not
/// written); `Changed: <words>.`
fn commit(paths: &SeatPaths, account: &str, next: &Setting, words: &str) -> Result<String, String> {
    seat::append_audit(paths, account, words)
        .map_err(|e| format!("The audit file could not be written, so nothing changed: {e}"))?;
    if let Err(e) = seat::write(paths, next) {
        let _ = seat::append_audit(paths, account, &format!("not applied ({words}): {e}"));
        return Err(format!(
            "The setting could not be written ({}): {e}",
            paths.file().display()
        ));
    }
    Ok(format!("Changed: {words}."))
}

fn read_secrets(paths: &SeatPaths) -> Result<notify::Secrets, String> {
    notify::read_secrets(paths, true).map_err(|why| {
        format!(
            "The notification secrets file is not honoured, so nothing is changed: {why}. Fix \
             it (mode 0600), or remove it and add the channels again."
        )
    })
}

/// `add-notify`: the channel, its secrets asked for at the terminal with no echo,
/// the secrets written to their own file and the channel to the setting. Its last
/// test is none, so walk-away waits for `test-notify`.
fn add_notify(
    paths: &SeatPaths,
    current: &Setting,
    mut channel: Channel,
    console: &mut dyn Console,
) -> Result<String, String> {
    if cfg!(windows) {
        return Err(NOT_ON_WINDOWS.into());
    }
    let name = channel.name.clone();
    if current.notify.iter().any(|c| c.name == name) {
        return Err(format!(
            "A notification channel named \"{name}\" is there already."
        ));
    }
    if current.notify.len() >= notify::MAX_CHANNELS {
        return Err(format!(
            "The setting holds at most {} notification channels.",
            notify::MAX_CHANNELS
        ));
    }
    let mut secrets = read_secrets(paths)?;
    let secret = match &mut channel.kind {
        Kind::Webhook { host, header } => {
            let url = console.password("Webhook URL (kept secret, not shown): ")?;
            let url = url.trim().to_owned();
            *host = notify::check_webhook_url(&url)
                .map_err(|why| format!("That webhook URL is not used: {why}; nothing changed."))?;
            let mut s = json!({"url": url});
            if let Some(h) = header {
                let v = console.password(&format!("Value of the {h} header (kept secret): "))?;
                if v.is_empty() || v.chars().any(char::is_control) {
                    return Err(format!(
                        "The {h} header's value is empty or holds a control character (a \
                         line break, a tab); nothing changed."
                    ));
                }
                s["header_value"] = Value::from(v);
            }
            s
        }
        Kind::Email { user: Some(u), .. } => {
            let p = console.password(&format!("SMTP password for {u} (kept secret): "))?;
            json!({"password": p})
        }
        Kind::Email { user: None, .. } => json!({}),
    };
    let words = format!(
        "notify channel \"{name}\" added ({} to {}, events {})",
        channel.kind_name(),
        channel.host(),
        channel.events.join(",")
    );
    let mut next = current.clone();
    next.notify.push(channel);
    let account = console.account();
    seat::append_audit(paths, &account, &format!("{words}: secrets written"))
        .map_err(|e| format!("The audit file could not be written, so nothing changed: {e}"))?;
    secrets.insert(name, secret);
    write_secrets(paths, &secrets)?;
    commit(paths, &account, &next, &words)
}

/// `remove-notify`: the channel and its secrets go.
fn remove_notify(
    paths: &SeatPaths,
    current: &Setting,
    name: &str,
    console: &mut dyn Console,
) -> Result<String, String> {
    if !current.notify.iter().any(|c| c.name == name) {
        return Err(format!(
            "No notification channel named \"{name}\" is there."
        ));
    }
    let mut next = current.clone();
    next.notify.retain(|c| c.name != name);
    let words = format!("notify channel \"{name}\" removed");
    let out = commit(paths, &console.account(), &next, &words)?;
    let mut secrets = read_secrets(paths)?;
    if secrets.remove(name).is_some() {
        write_secrets(paths, &secrets)?;
    }
    Ok(out)
}

/// Why notifications are not configured on Windows: the secrets file would need an
/// access list giving the service's account alone read, and that account cannot be
/// named cleanly (the service runs as whoever starts it).
pub const NOT_ON_WINDOWS: &str = "Notification channels cannot be configured on Windows \
    yet: their secrets file would need an access list naming the account the control \
    service runs as, and that account cannot be named cleanly here. Nothing changed. \
    Walk-away hand-offs, which need a channel, are refused on this station.";

/// How long `test-notify` waits for the service's answer: longer than its three
/// attempts at a channel that does not answer.
pub const TEST_WAIT: std::time::Duration = std::time::Duration::from_secs(90);

/// `test-notify`: the running service sends the test, so it proves what walk-away
/// relies on (the service's account, its secrets file, its network), not what root
/// can do. The command records the channel's last test as requested
/// ([`notify::TEST_REQUESTED`]) in the setting, which the service reads within its
/// look; the service sends the test to that channel and writes the outcome to
/// [`notify::RESULTS`], which this command made for it and reads back, waiting at
/// most `wait`. The outcome becomes the channel's last test. `Err` when it was not
/// delivered or the service did not answer, after recording that.
pub fn test_notify(
    paths: &SeatPaths,
    current: &Setting,
    name: &str,
    console: &mut dyn Console,
    wait: std::time::Duration,
) -> Result<String, String> {
    if cfg!(windows) {
        return Err(NOT_ON_WINDOWS.into());
    }
    let Some(i) = current.notify.iter().position(|c| c.name == name) else {
        return Err(format!(
            "No notification channel named \"{name}\" is there."
        ));
    };
    if !current.enabled {
        return Err(
            "The agent seat is off, and the service sends notifications only while it is \
             on. Turn it on (enable), then test the channel."
                .into(),
        );
    }
    let results = paths.notify_results();
    let mut answers: Map<String, Value> = std::fs::read(&results)
        .ok()
        .and_then(|b| serde_json::from_slice(&b).ok())
        .unwrap_or_default();
    answers.remove(name);
    write_for_service(&results, &Value::Object(answers))?;
    let now = || {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap_or_default()
    };
    let at = seat::utc_iso(now().as_secs_f64());
    let asked = format!("{} ({})", notify::TEST_REQUESTED, now().as_nanos());
    let key = format!("{at} {asked}");
    let mut next = current.clone();
    next.notify[i].last_test = Some(notify::LastTest {
        at,
        ok: false,
        detail: asked.clone(),
    });
    let account = console.account();
    commit(
        paths,
        &account,
        &next,
        &format!("notify channel \"{name}\" test requested of the service"),
    )?;
    let t0 = std::time::Instant::now();
    let answer = loop {
        let found = std::fs::read(&results)
            .ok()
            .and_then(|b| serde_json::from_slice::<Map<String, Value>>(&b).ok())
            .and_then(|m| m.get(name).cloned())
            .filter(|a| a["request"] == key.as_str());
        if let Some(a) = found {
            break Some((
                a["ok"].as_bool().unwrap_or(false),
                a["detail"].as_str().unwrap_or_default().to_owned(),
            ));
        }
        if t0.elapsed() >= wait {
            break None;
        }
        std::thread::sleep(std::time::Duration::from_millis(200));
    };
    let (ok, detail) = answer.unwrap_or_else(|| {
        (
            false,
            format!(
                "the service did not answer within {} s (is it running, with the seat on?)",
                wait.as_secs()
            ),
        )
    });
    // The setting as it is now: another change may have come meanwhile.
    let mut latest = seat::read(paths)
        .map_err(|why| format!("The setting could not be read again: {why}"))?
        .unwrap_or_default();
    let Some(c) = latest.notify.iter_mut().find(|c| c.name == name) else {
        return Err(format!(
            "The channel \"{name}\" was removed while its test was sent."
        ));
    };
    if c.last_test.as_ref().map(|t| t.detail.as_str()) != Some(asked.as_str()) {
        return Err(format!(
            "Another test of \"{name}\" was asked for meanwhile; this one is not recorded."
        ));
    }
    c.last_test = Some(notify::LastTest {
        at: seat::utc_iso(now().as_secs_f64()),
        ok,
        detail: detail.clone(),
    });
    let words = if ok {
        format!("notify channel \"{name}\" tested by the service: delivered ({detail})")
    } else {
        format!("notify channel \"{name}\" tested by the service: not delivered ({detail})")
    };
    let out = commit(paths, &account, &latest, &words)?;
    if ok {
        Ok(out)
    } else {
        Err(format!(
            "The service's test message was not delivered: {detail}. The channel's last test \
             is recorded as failed, so walk-away is refused until a test succeeds."
        ))
    }
}

fn new_password(console: &mut dyn Console) -> Result<String, String> {
    let first = console.password("New Hertzforge admin password: ")?;
    if first.chars().count() < seat::MIN_PASSWORD {
        return Err(format!(
            "The admin password needs at least {} characters; nothing changed.",
            seat::MIN_PASSWORD
        ));
    }
    let again = console.password("The same password again: ")?;
    if first != again {
        return Err("The two passwords differ; nothing changed.".into());
    }
    seat::hash_password(&first)
}

/// What makes a certificate the agent listener accepts, on the agent box. `openssl` on a
/// Mac makes a version 1 certificate unless it is given an extension to carry.
const MAKE_CERTIFICATE: &str = "openssl req -x509 -newkey rsa:3072 -sha256 -nodes -days 365 \
    -subj \"/CN=agent box\" -addext \"basicConstraints=critical,CA:FALSE\" \
    -keyout agent_key.pem -out agent_cert.pem";

/// A client's fingerprint, typed or read from its certificate's PEM file. A file whose
/// certificate the listener could not read (version 1) is refused here, where the reason
/// can be said: a handshake that fails names none.
fn client_fingerprint(text: &str) -> Result<String, String> {
    if let Ok(fp) = seat::normalize_fingerprint(text) {
        return Ok(fp);
    }
    use rustls::pki_types::{pem::PemObject, CertificateDer};
    let cert = CertificateDer::from_pem_file(text).map_err(|e| {
        format!("{text} is neither a SHA-256 fingerprint nor a readable PEM certificate ({e})")
    })?;
    rustls::server::ParsedCertificate::try_from(&cert).map_err(|e| {
        format!(
            "{text} is not a certificate the agent listener accepts ({e}); it must be X.509 \
             version 3. Make another on the agent box with\n\n    {MAKE_CERTIFICATE}\n"
        )
    })?;
    Ok(seat::fingerprint(cert.as_ref()))
}

/// The station's self-signed certificate and its key, beside the setting; its
/// fingerprint. The key is readable by its owner alone: on Unix the account that
/// ran `sudo` (the one that runs the service), otherwise root.
fn make_certificate(paths: &SeatPaths) -> Result<String, String> {
    let made = rcgen::generate_simple_self_signed(vec!["hertzforge-station".to_owned()])
        .map_err(|e| format!("The station certificate could not be made: {e}"))?;
    let fp = seat::fingerprint(made.cert.der());
    seat::write_atomic(
        &paths.key(),
        made.key_pair.serialize_pem().as_bytes(),
        0o600,
    )
    .map_err(|e| format!("The station key could not be written: {e}"))?;
    #[cfg(unix)]
    if let Some(uid) = std::env::var("SUDO_UID")
        .ok()
        .and_then(|u| u.parse::<u32>().ok())
    {
        std::os::unix::fs::chown(paths.key(), Some(uid), None)
            .map_err(|e| format!("The station key's owner could not be set: {e}"))?;
    }
    seat::write_public(&paths.cert(), made.cert.pem().as_bytes())
        .map_err(|e| format!("The station certificate could not be written: {e}"))?;
    Ok(fp)
}

/// The station certificate's fingerprint, if there is one.
pub fn station_fingerprint(paths: &SeatPaths) -> Option<String> {
    use rustls::pki_types::{pem::PemObject, CertificateDer};
    CertificateDer::from_pem_file(paths.cert())
        .ok()
        .map(|c| seat::fingerprint(c.as_ref()))
}

fn status(paths: &SeatPaths) -> Result<String, String> {
    let mut out = format!("Setting: {}\n", paths.file().display());
    match seat::read(paths) {
        Ok(None) => out.push_str(&format!(
            "Agent seat: off (no setting file)\nAdmin password: {}\n",
            if paths.password().exists() {
                "set"
            } else {
                "not set"
            }
        )),
        Err(why) => out.push_str(&format!("Agent seat: off (not honoured: {why})\n")),
        Ok(Some(s)) => {
            let summary = seat::SeatSummary::of(Ok(Some(s.clone())));
            out.push_str(&format!(
                "Agent seat: {}\nSite ceiling: {}\nListen: {}\nAdmin password: {}\n",
                if summary.enabled {
                    "on".to_owned()
                } else {
                    match summary.problem {
                        Some(p) => format!("off ({p})"),
                        None => "off".to_owned(),
                    }
                },
                s.site_ceiling,
                s.listen,
                if s.password_set { "set" } else { "not set" },
            ));
            out.push_str(&format!(
                "Walk-away: {}\n",
                if s.walk_away { "allowed" } else { "refused" }
            ));
            if s.notify.is_empty() {
                out.push_str("Notification channels: none\n");
            } else {
                out.push_str("Notification channels:\n");
                for c in &s.notify {
                    let test = match &c.last_test {
                        Some(t) if t.ok => format!("last test {} delivered ({})", t.at, t.detail),
                        Some(t) => format!("last test {} not delivered ({})", t.at, t.detail),
                        None => "not tested".to_owned(),
                    };
                    out.push_str(&format!(
                        "  {}  {} to {}  events {}  {test}\n",
                        c.name,
                        c.kind_name(),
                        c.host(),
                        c.events.join(",")
                    ));
                }
            }
            if s.clients.is_empty() {
                out.push_str("Installed clients: none\n");
            } else {
                out.push_str("Installed clients:\n");
                for c in &s.clients {
                    out.push_str(&format!(
                        "  {}  ceiling {}  sha256 {}\n",
                        c.name, c.ceiling, c.sha256
                    ));
                }
            }
        }
    }
    match station_fingerprint(paths) {
        Some(fp) => out.push_str(&format!("Station certificate sha256: {fp}\n")),
        None => out.push_str("Station certificate: none yet (made at the first enable)\n"),
    }
    Ok(out.trim_end().to_owned())
}

/// The folder before a change: one just made gets the rules (mode 0755; on Windows
/// Administrators own it and nobody else may write it, as `C:\\ProgramData` lets
/// Users add files); one already there is checked, as it stands, and refused when
/// the service would not honour it. It is never put right silently: a folder others
/// could write may hold files they changed.
pub fn prepare_folder(paths: &SeatPaths, existed: bool) -> Result<(), String> {
    if existed {
        return seat::check_folder(paths).map_err(|why| {
            format!(
                "The folder is not one the service would honour, so nothing is changed: {why}. \
                 Fix it (owner root or Administrators, writable by nobody else), or remove it \
                 and its files to start again."
            )
        });
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = std::fs::set_permissions(paths.dir(), std::fs::Permissions::from_mode(0o755));
    }
    #[cfg(windows)]
    hertzforge_capture::winsec::set(paths.dir(), crate::seat_acl::FOLDER_SDDL).map_err(|e| {
        format!(
            "the folder {}'s owner and access list cannot be set ({e}); run this from an \
             administrator prompt",
            paths.dir().display()
        )
    })?;
    Ok(())
}

/// `sds-control seat ...` from `main`: print, and the exit code. It works on the
/// system folder alone, in every build.
pub fn main(args: &[String]) -> i32 {
    match args.first().map(String::as_str) {
        None => {
            eprintln!("{USAGE}");
            return 2;
        }
        Some("-h" | "--help" | "help") => {
            println!("{USAGE}");
            return 0;
        }
        _ => {}
    }
    // The arguments first: a mistake is told before anything is made or asked.
    let command = args[0].as_str();
    let checked = if command == "status" {
        no_more(&args[1..], 0)
    } else {
        Change::parse(command, &args[1..]).map(|_| ())
    };
    if let Err(e) = checked {
        eprintln!("sds-control seat: {e}");
        return 2;
    }
    // A change is root's alone (the file rules honour no other owner): refused
    // here, before a prompt, rather than at the first file it cannot write. On
    // Windows the folder's owner and list below can only be set from an
    // administrator prompt, and say so.
    #[cfg(unix)]
    if command != "status" && !nix::unistd::geteuid().is_root() {
        eprintln!(
            "sds-control seat: {command} changes the station's seat setting, which only root \
             may do; nothing was changed. Run it with sudo: sudo sds-control seat {}",
            args.join(" ")
        );
        return 1;
    }
    let paths = SeatPaths::system();
    // The folder is made for a change, never for `status`.
    let existed = paths.dir().exists();
    if args.first().map(String::as_str) != Some("status") {
        if let Err(e) = std::fs::create_dir_all(paths.dir()) {
            eprintln!(
                "sds-control seat: the folder {} cannot be made ({e}); run this as an \
                 administrator (sudo on macOS and Linux)",
                paths.dir().display()
            );
            return 1;
        }
    }
    if args.first().map(String::as_str) != Some("status") {
        if let Err(e) = prepare_folder(&paths, existed) {
            eprintln!("sds-control seat: {e}");
            return 1;
        }
    }
    match run(&paths, args, &mut Terminal) {
        Ok(words) => {
            println!("{words}");
            0
        }
        Err(e) => {
            eprintln!("sds-control seat: {e}");
            1
        }
    }
}

/// Write the notification secrets file whole (only this command writes it): mode 0600, and on Unix owned by the account that
/// ran `sudo` (the one that runs the service, as the station key is), so the
/// service can read it and nobody else can.
pub(crate) fn write_secrets(paths: &SeatPaths, secrets: &notify::Secrets) -> Result<(), String> {
    write_for_service(&paths.notify_secrets(), &Value::Object(secrets.clone()))
}

/// Write `value` to `file` whole: mode 0600, and on Unix owned by the account that
/// ran `sudo` (the one that runs the service), as the station key is.
fn write_for_service(file: &std::path::Path, value: &Value) -> Result<(), String> {
    let mut text = serde_json::to_string_pretty(value).map_err(|e| e.to_string())?;
    text.push('\n');
    crate::seat_setting::write_atomic(file, text.as_bytes(), 0o600)
        .map_err(|e| format!("{} could not be written: {e}", file.display()))?;
    #[cfg(unix)]
    if let Some(uid) = std::env::var("SUDO_UID")
        .ok()
        .and_then(|u| u.parse::<u32>().ok())
    {
        std::os::unix::fs::chown(file, Some(uid), None)
            .map_err(|e| format!("{}'s owner could not be set: {e}", file.display()))?;
    }
    Ok(())
}
