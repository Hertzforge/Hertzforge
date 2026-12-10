//! `sds-control seat ...`: the station-side admin command for the agent seat
//! setting (docs/agent-seat.md). It runs on the station, as the account that may
//! write the system configuration folder (root through `sudo` on macOS and Linux,
//! an administrator on Windows), and asks for the Hertzforge admin password at the
//! terminal with no echo. Each change is written whole (a temporary file and a
//! rename) and appended as one line to the audit file beside it. The password's
//! hash has a file of its own, root's alone ([`seat::PASSWORD`]).
//!
//! No protocol method reaches anything here.

use crate::seat_setting::{self as seat, InstalledClient, SeatPaths, Setting};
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
  remove-client <name>                    remove an installed agent client";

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
        })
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

/// A client's fingerprint, typed or read from its certificate's PEM file.
fn client_fingerprint(text: &str) -> Result<String, String> {
    if let Ok(fp) = seat::normalize_fingerprint(text) {
        return Ok(fp);
    }
    use rustls::pki_types::{pem::PemObject, CertificateDer};
    let cert = CertificateDer::from_pem_file(text).map_err(|e| {
        format!("{text} is neither a SHA-256 fingerprint nor a readable PEM certificate ({e})")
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
    seat::write_atomic(&paths.cert(), made.cert.pem().as_bytes(), 0o644)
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
