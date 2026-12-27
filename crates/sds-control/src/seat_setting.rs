//! The station's agent seat setting (docs/agent-seat.md).
//!
//! One file in the station's system configuration folder holds whether the agent
//! seat is on, the site's ceiling level, the agent listener's address and the
//! installed agent clients; a second file beside it, readable by root alone, holds
//! the Argon2id hash of the Hertzforge admin password. A fresh install has neither,
//! and no setting file is off. Only the station-side admin command (`sds-control
//! seat ...`, [`crate::seat_admin`]) writes them; no protocol method does, and the
//! service never reads the password file, only sees that it is there.
//!
//! The service honours the setting only when it passes the file rules ([`read`]): on
//! Unix the files and their folder are owned by root and writable by nobody else,
//! the password file is readable by nobody else either, and the files are plain
//! files, not links. A setting that fails is not honoured, and the seat is off with
//! the reason said. On Windows the folder and the setting file are owned by
//! Administrators or SYSTEM and let nobody else write ([`crate::seat_acl`]); the
//! password file, whose list the service cannot read, is a plain file there.

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::io::Write;
use std::net::SocketAddr;
use std::path::{Path, PathBuf};
use std::sync::{Arc, RwLock};

/// The admin password's hash (a PHC string), root's alone (mode 0600).
pub const PASSWORD: &str = "seat_admin_password";
/// The setting's file name, in the folder [`SeatPaths`] names.
pub const FILE: &str = "seat.json";
/// The append-only audit file beside it: one line per change.
pub const AUDIT: &str = "seat_audit.log";
/// The station's self-signed certificate for the agent listener (PEM).
pub const CERT: &str = "seat_cert.pem";
/// The certificate's private key (PEM).
pub const KEY: &str = "seat_key.pem";
/// The agent listener's address when the administrator names none: loopback, so an
/// agent box on the network is reached only once the administrator says where.
pub const DEFAULT_LISTEN: &str = "127.0.0.1:8794";
/// The highest seat level.
pub const MAX_LEVEL: u8 = 3;
/// The file format's version.
pub const VERSION: u64 = 1;
/// The shortest admin password the command accepts.
pub const MIN_PASSWORD: usize = 12;
/// The longest installed client name.
pub const MAX_NAME: usize = 64;

/// Where the setting lives, and whom its files may belong to.
#[derive(Debug, Clone)]
pub struct SeatPaths {
    dir: PathBuf,
    /// The owners (Unix user ids) the file and its folder may have: root alone,
    /// outside the package's own tests.
    #[cfg_attr(not(unix), allow(dead_code))]
    owners: Vec<u32>,
}

impl SeatPaths {
    /// The station's system configuration folder: macOS
    /// `/Library/Application Support/Hertzforge`, Windows `C:\ProgramData\Hertzforge`
    /// (fixed, not read from the environment, which the user who starts the service
    /// sets), elsewhere `/etc/hertzforge`.
    pub fn system() -> SeatPaths {
        let dir = if cfg!(target_os = "macos") {
            PathBuf::from("/Library/Application Support/Hertzforge")
        } else if cfg!(windows) {
            PathBuf::from(r"C:\ProgramData\Hertzforge")
        } else {
            PathBuf::from("/etc/hertzforge")
        };
        SeatPaths {
            dir,
            owners: vec![0],
        }
    }

    /// A folder of a test's own, whose files may belong to root or to the folder's
    /// owner. Only with the `seat-test-folder` feature, which only this package's
    /// own tests turn on.
    #[cfg(feature = "seat-test-folder")]
    pub fn for_tests(dir: impl Into<PathBuf>) -> SeatPaths {
        let dir = dir.into();
        #[cfg_attr(not(unix), allow(unused_mut))]
        let mut owners = vec![0];
        #[cfg(unix)]
        {
            use std::os::unix::fs::MetadataExt;
            if let Ok(m) = std::fs::metadata(&dir) {
                owners.push(m.uid());
            }
        }
        SeatPaths { dir, owners }
    }

    /// A folder of a test's own whose files may belong only to `owners`.
    #[cfg(feature = "seat-test-folder")]
    pub fn for_tests_owned_by(dir: impl Into<PathBuf>, owners: Vec<u32>) -> SeatPaths {
        SeatPaths {
            dir: dir.into(),
            owners,
        }
    }

    pub fn dir(&self) -> &Path {
        &self.dir
    }
    pub fn file(&self) -> PathBuf {
        self.dir.join(FILE)
    }
    pub fn audit(&self) -> PathBuf {
        self.dir.join(AUDIT)
    }
    pub fn cert(&self) -> PathBuf {
        self.dir.join(CERT)
    }
    pub fn key(&self) -> PathBuf {
        self.dir.join(KEY)
    }
    pub fn password(&self) -> PathBuf {
        self.dir.join(PASSWORD)
    }
}

/// An installed agent client.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InstalledClient {
    pub name: String,
    /// The SHA-256 of its certificate (DER), 64 lowercase hex digits.
    pub sha256: String,
    /// Its own ceiling level, 0 to 3.
    pub ceiling: u8,
}

/// The setting as the file holds it, and whether the admin password file is there.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Setting {
    pub enabled: bool,
    pub site_ceiling: u8,
    pub listen: SocketAddr,
    pub clients: Vec<InstalledClient>,
    /// The site allows a walk-away hand-off (a series with no person present).
    pub walk_away: bool,
    /// The notification channels ([`crate::notify`]); their secrets are in a file
    /// of their own.
    pub notify: Vec<crate::notify::Channel>,
    /// Whether the admin password file is there and passes the file rules ([`read`]
    /// says; not in the setting file, and never the hash itself).
    pub password_set: bool,
}

impl Default for Setting {
    fn default() -> Self {
        Setting {
            enabled: false,
            site_ceiling: 0,
            listen: DEFAULT_LISTEN.parse().expect("the default address parses"),
            clients: Vec::new(),
            walk_away: false,
            notify: Vec::new(),
            password_set: false,
        }
    }
}

impl Setting {
    /// The file's text.
    /// `walk_away` and `notify` are written only when set, so a setting without
    /// them is the file it was before they were.
    pub fn to_json(&self) -> Value {
        let mut v = json!({
            "version": VERSION,
            "enabled": self.enabled,
            "site_ceiling": self.site_ceiling,
            "listen": self.listen.to_string(),
            "clients": self.clients.iter().map(|c| json!({
                "name": c.name, "sha256": c.sha256, "ceiling": c.ceiling,
            })).collect::<Vec<_>>(),
        });
        if self.walk_away {
            v["walk_away"] = Value::Bool(true);
        }
        if !self.notify.is_empty() {
            v["notify"] = self.notify.iter().map(|c| c.to_json()).collect();
        }
        v
    }

    /// The setting a file's text holds, every member checked; unknown members are
    /// refused, so nothing the service does not read can ride in the file.
    pub fn parse(text: &str) -> Result<Setting, String> {
        let v: Value =
            serde_json::from_str(text).map_err(|e| format!("it is not readable JSON: {e}"))?;
        let o = v.as_object().ok_or("it is not a JSON object")?;
        const KNOWN: [&str; 7] = [
            "version",
            "enabled",
            "site_ceiling",
            "listen",
            "clients",
            "walk_away",
            "notify",
        ];
        if let Some(k) = o.keys().find(|k| !KNOWN.contains(&k.as_str())) {
            return Err(format!(
                "it has a member this version does not read: \"{k}\""
            ));
        }
        if o.get("version").and_then(Value::as_u64) != Some(VERSION) {
            return Err(format!("its version is not {VERSION}"));
        }
        let enabled = o
            .get("enabled")
            .and_then(Value::as_bool)
            .ok_or("\"enabled\" is not true or false")?;
        let site_ceiling = level(o.get("site_ceiling"), "site_ceiling")?;
        let listen = o
            .get("listen")
            .and_then(Value::as_str)
            .ok_or("\"listen\" is not an address")?;
        let listen: SocketAddr = listen
            .parse()
            .map_err(|_| format!("\"listen\" ({listen}) is not an address and port"))?;
        let mut clients: Vec<InstalledClient> = Vec::new();
        for c in o
            .get("clients")
            .and_then(Value::as_array)
            .ok_or("\"clients\" is not a list")?
        {
            let c = c.as_object().ok_or("a client is not an object")?;
            if let Some(k) = c
                .keys()
                .find(|k| !["name", "sha256", "ceiling"].contains(&k.as_str()))
            {
                return Err(format!(
                    "a client has a member this version does not read: \"{k}\""
                ));
            }
            let name = c
                .get("name")
                .and_then(Value::as_str)
                .ok_or("a client has no name")?;
            check_name(name)?;
            let sha = c
                .get("sha256")
                .and_then(Value::as_str)
                .ok_or_else(|| format!("client \"{name}\" has no sha256"))?;
            if sha.len() != 64
                || !sha
                    .bytes()
                    .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
            {
                return Err(format!(
                    "client \"{name}\": sha256 is not 64 lowercase hex digits"
                ));
            }
            let ceiling = level(c.get("ceiling"), "ceiling")?;
            if clients.iter().any(|x| x.name == name) {
                return Err(format!("client \"{name}\" is installed twice"));
            }
            if clients.iter().any(|x| x.sha256 == sha) {
                return Err(format!(
                    "client \"{name}\": its certificate is installed twice"
                ));
            }
            clients.push(InstalledClient {
                name: name.to_owned(),
                sha256: sha.to_owned(),
                ceiling,
            });
        }
        let walk_away = match o.get("walk_away") {
            None => false,
            Some(v) => v.as_bool().ok_or("\"walk_away\" is not true or false")?,
        };
        let mut notify: Vec<crate::notify::Channel> = Vec::new();
        if let Some(list) = o.get("notify") {
            for c in list.as_array().ok_or("\"notify\" is not a list")? {
                let c = crate::notify::Channel::parse(c)?;
                if notify.iter().any(|x| x.name == c.name) {
                    return Err(format!(
                        "notification channel \"{}\" is there twice",
                        c.name
                    ));
                }
                notify.push(c);
            }
            if notify.len() > crate::notify::MAX_CHANNELS {
                return Err(format!(
                    "it has more than {} notification channels",
                    crate::notify::MAX_CHANNELS
                ));
            }
        }
        Ok(Setting {
            enabled,
            site_ceiling,
            listen,
            clients,
            walk_away,
            notify,
            password_set: false,
        })
    }
}

fn level(v: Option<&Value>, what: &str) -> Result<u8, String> {
    match v.and_then(Value::as_u64) {
        Some(n) if n <= u64::from(MAX_LEVEL) => Ok(n as u8),
        _ => Err(format!("\"{what}\" is not a level from 0 to {MAX_LEVEL}")),
    }
}

/// An installed client's name: 1 to 64 printable characters, no control
/// characters (it reaches run logs and the audit file).
pub fn check_name(name: &str) -> Result<(), String> {
    if name.trim().is_empty() || name.chars().count() > MAX_NAME {
        return Err(format!("a client name has 1 to {MAX_NAME} characters"));
    }
    if name.chars().any(char::is_control) {
        return Err("a client name has no control characters".into());
    }
    Ok(())
}

/// The SHA-256 of a certificate's DER bytes, 64 lowercase hex digits.
pub fn fingerprint(der: &[u8]) -> String {
    Sha256::digest(der)
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// A fingerprint as an administrator may type it (upper or lower case, with or
/// without colons or spaces), as the setting holds it.
pub fn normalize_fingerprint(text: &str) -> Result<String, String> {
    let hex: String = text
        .chars()
        .filter(|c| !matches!(c, ':' | ' '))
        .map(|c| c.to_ascii_lowercase())
        .collect();
    if hex.len() == 64 && hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        Ok(hex)
    } else {
        Err(format!(
            "\"{text}\" is not a SHA-256 fingerprint (64 hex digits, colons allowed)"
        ))
    }
}

/// The Argon2id hash of `password`, as a PHC string.
pub fn hash_password(password: &str) -> Result<String, String> {
    use argon2::password_hash::{rand_core::OsRng, PasswordHasher, SaltString};
    let salt = SaltString::generate(&mut OsRng);
    argon2::Argon2::default()
        .hash_password(password.as_bytes(), &salt)
        .map(|h| h.to_string())
        .map_err(|e| format!("the password could not be hashed: {e}"))
}

/// Whether `password` is the one `hash` was made from.
pub fn verify_password(hash: &str, password: &str) -> bool {
    use argon2::password_hash::{PasswordHash, PasswordVerifier};
    match PasswordHash::new(hash) {
        Ok(h) => argon2::Argon2::default()
            .verify_password(password.as_bytes(), &h)
            .is_ok(),
        Err(_) => false,
    }
}

/// Why a file is not honoured, when the file rules refuse it: the owner, the mode
/// and the kind of the file and of its folder. A `private` file may not be read
/// by its group or by others either.
fn check_rules(paths: &SeatPaths, path: &Path, what: &str, private: bool) -> Result<(), String> {
    let m = std::fs::symlink_metadata(path)
        .map_err(|e| format!("its {what} {} cannot be read: {e}", path.display()))?;
    if m.file_type().is_symlink() {
        return Err(format!("its {what} {} is a link", path.display()));
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        if !paths.owners.contains(&m.uid()) {
            return Err(format!(
                "its {what} {} is owned by user {}, not by root",
                path.display(),
                m.uid()
            ));
        }
        if m.mode() & 0o022 != 0 {
            return Err(format!(
                "its {what} {} can be written by its group or by others (mode {:o})",
                path.display(),
                m.mode() & 0o7777
            ));
        }
        if private && m.mode() & 0o077 != 0 {
            return Err(format!(
                "its {what} {} can be read by its group or by others (mode {:o})",
                path.display(),
                m.mode() & 0o7777
            ));
        }
    }
    #[cfg(windows)]
    {
        let _ = paths;
        // The password file's list has its own rule ([`password_file_there`]).
        if !private {
            crate::seat_acl::rules(hertzforge_capture::winsec::read(path))
                .map_err(|why| format!("its {what} {} {why}", path.display()))?;
        }
    }
    #[cfg(not(any(unix, windows)))]
    let _ = (paths, private);
    Ok(())
}

/// Give a test's own seat folder the rules a station's folder has, as the admin
/// command does: mode 0755 on Unix; on Windows the owner and protected access list
/// [`crate::seat_acl::FOLDER_SDDL`], which only an elevated process may set (an
/// ordinary account cannot make Administrators the owner). `Err` says why it could
/// not, for the test to say it is skipped. Only with the `seat-test-folder` feature.
#[cfg(feature = "seat-test-folder")]
pub fn secure_test_folder(dir: &Path) -> Result<(), String> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o755))
            .map_err(|e| format!("the test folder {} cannot be made 0755: {e}", dir.display()))?;
    }
    #[cfg(windows)]
    hertzforge_capture::winsec::set(dir, crate::seat_acl::FOLDER_SDDL).map_err(|e| {
        format!(
            "the test folder {} cannot be given the station folder's owner and access list \
             ({e}); run the tests from an administrator prompt to include this test",
            dir.display()
        )
    })?;
    #[cfg(not(any(unix, windows)))]
    let _ = dir;
    Ok(())
}

/// Why the folder is not one the service would honour, if it is not (the admin
/// command checks it before it writes anything there, a first setting included).
pub fn check_folder(paths: &SeatPaths) -> Result<(), String> {
    check_rules(paths, paths.dir(), "folder", false)
}

/// The setting, if the file is there and passes the file rules. `Ok(None)`: no
/// file (the seat is off). `Err`: a file that is not honoured, and why.
pub fn read(paths: &SeatPaths) -> Result<Option<Setting>, String> {
    let file = paths.file();
    match std::fs::symlink_metadata(&file) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("{} cannot be read: {e}", file.display())),
        Ok(m) if m.file_type().is_symlink() || !m.is_file() => {
            return Err(format!("{} is not a plain file", file.display()))
        }
        Ok(_) => {}
    }
    check_rules(paths, paths.dir(), "folder", false)?;
    check_rules(paths, &file, "file", false)?;
    let text = std::fs::read_to_string(&file)
        .map_err(|e| format!("{} cannot be read: {e}", file.display()))?;
    let mut setting = Setting::parse(&text)
        .map_err(|e| format!("{} is not a seat setting: {e}", file.display()))?;
    setting.password_set = password_file_there(paths, false)?;
    Ok(Some(setting))
}

/// Whether the admin password file is there, as the file rules allow it (owner
/// root, a plain file, readable and writable by root alone; on Windows owned by
/// Administrators or SYSTEM and readable by them alone). Its contents are not
/// read: the service runs as another account and has no use for the hash. On
/// Windows the service may be kept from reading the file's list by that very
/// list; it then relies on the admin command (`admin`), which must read it and
/// checks it before each change ([`crate::seat_acl::private_rules`]).
fn password_file_there(paths: &SeatPaths, admin: bool) -> Result<bool, String> {
    let file = paths.password();
    match std::fs::symlink_metadata(&file) {
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(false),
        Err(e) => return Err(format!("{} cannot be read: {e}", file.display())),
        Ok(m) if m.file_type().is_symlink() || !m.is_file() => {
            return Err(format!("{} is not a plain file", file.display()))
        }
        Ok(_) => {}
    }
    check_rules(paths, &file, "password file", true)?;
    #[cfg(windows)]
    crate::seat_acl::private_rules(hertzforge_capture::winsec::read(&file), admin)
        .map_err(|why| format!("its password file {} {why}", file.display()))?;
    #[cfg(not(windows))]
    let _ = admin;
    Ok(true)
}

/// The admin password's hash, for the admin command (which runs as root): `None`
/// before the first `set-password`; refused when the file breaks the rules or holds
/// no Argon2id hash.
pub fn read_password(paths: &SeatPaths) -> Result<Option<String>, String> {
    if !password_file_there(paths, true)? {
        return Ok(None);
    }
    let file = paths.password();
    let text = std::fs::read_to_string(&file)
        .map_err(|e| format!("{} cannot be read: {e}", file.display()))?;
    let hash = text.trim_end_matches(['\n', '\r']);
    match argon2::password_hash::PasswordHash::new(hash) {
        Ok(h) if h.algorithm.as_str() == "argon2id" => Ok(Some(hash.to_owned())),
        _ => Err(format!("{} holds no Argon2id hash", file.display())),
    }
}

/// Write the admin password file: the hash alone, root's alone (mode 0600; on
/// Windows SYSTEM's and Administrators' alone, [`crate::seat_acl::PASSWORD_SDDL`]).
pub fn write_password(paths: &SeatPaths, hash: &str) -> std::io::Result<()> {
    write_atomic_as(
        &paths.password(),
        format!("{hash}\n").as_bytes(),
        0o600,
        Some(crate::seat_acl::PASSWORD_SDDL),
    )
}

/// The setting as the service honours it: what agents and run records see. It
/// holds no password hash.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct SeatSummary {
    /// On: the file is there, passes the rules, says enabled and has an admin
    /// password.
    pub enabled: bool,
    /// The site's ceiling level; 0 while off.
    pub site_ceiling: u8,
    /// The agent listener's address while on.
    pub listen: Option<SocketAddr>,
    /// The installed clients while on (none while off).
    pub clients: Vec<InstalledClient>,
    /// The site allows a walk-away hand-off, while on.
    pub walk_away: bool,
    /// The notification channels while on (none while off); no secret.
    pub notify: Vec<crate::notify::Channel>,
    /// Why a setting file there is not honoured, in words.
    pub problem: Option<String>,
    /// A setting file is there (honoured or not). With none, `session.state` and
    /// `session.changed` carry no `agent_seat`, as before the seat.
    pub present: bool,
}

impl Default for SeatSummary {
    fn default() -> Self {
        SeatSummary::off(None)
    }
}

impl SeatSummary {
    pub fn off(problem: Option<String>) -> SeatSummary {
        SeatSummary {
            enabled: false,
            site_ceiling: 0,
            listen: None,
            clients: Vec::new(),
            walk_away: false,
            notify: Vec::new(),
            present: problem.is_some(),
            problem,
        }
    }

    /// What [`read`] gave, as the service honours it.
    pub fn of(read: Result<Option<Setting>, String>) -> SeatSummary {
        match read {
            Ok(None) => SeatSummary::off(None),
            Err(why) => SeatSummary::off(Some(format!(
                "the station's seat setting is not honoured: {why}"
            ))),
            Ok(Some(s)) if !s.enabled => SeatSummary {
                present: true,
                ..SeatSummary::off(None)
            },
            Ok(Some(s)) if !s.password_set => SeatSummary::off(Some(
                "the station's seat setting is not honoured: it is enabled but has no admin \
                 password"
                    .into(),
            )),
            Ok(Some(s)) => SeatSummary {
                enabled: true,
                site_ceiling: s.site_ceiling,
                listen: Some(s.listen),
                clients: s.clients,
                walk_away: s.walk_away,
                notify: s.notify,
                problem: None,
                present: true,
            },
        }
    }

    /// The installed client a certificate's fingerprint names, while on.
    pub fn client(&self, sha256: &str) -> Option<&InstalledClient> {
        if !self.enabled {
            return None;
        }
        self.clients.iter().find(|c| c.sha256 == sha256)
    }

    /// Why a walk-away hand-off (a series with no person present) is refused now,
    /// by its reason and in words: the site must allow it, and at least one
    /// notification channel must be configured whose last test succeeded.
    pub fn walk_away_refusal(&self) -> Option<(&'static str, String)> {
        if !self.enabled || !self.walk_away {
            return Some((
                "walk_away_not_allowed",
                "This station's seat setting does not allow walk-away; an administrator \
                 allows it on the station (sds-control seat walk-away on)."
                    .into(),
            ));
        }
        if self.notify.is_empty() {
            return Some((
                "walk_away_no_channel",
                "Walk-away needs a notification channel, so a person is told of alarms, \
                 ends and requests; none is configured (sds-control seat add-notify)."
                    .into(),
            ));
        }
        if !self
            .notify
            .iter()
            .any(crate::notify::Channel::takes_walk_away_events)
        {
            return Some((
                "walk_away_no_channel",
                "Walk-away needs a notification channel that takes alarms and requests for \
                 a person (--events with alarm and person); none does."
                    .into(),
            ));
        }
        if self.walk_away_channels().next().is_none() {
            return Some((
                "walk_away_untested",
                "Walk-away needs a notification channel that takes alarms and requests for \
                 a person and whose last test, sent by the service, succeeded; none has \
                 (sds-control seat test-notify <name>)."
                    .into(),
            ));
        }
        None
    }

    /// The channels walk-away relies on: each takes alarms and requests for a person,
    /// and its last test succeeded.
    pub fn walk_away_channels(&self) -> impl Iterator<Item = &crate::notify::Channel> {
        self.notify
            .iter()
            .filter(|c| c.takes_walk_away_events() && c.tested_ok())
    }

    /// The run log's words for the setting.
    pub fn words(&self) -> String {
        if self.enabled {
            let n = self.clients.len();
            format!(
                "agent seat: on, site ceiling {}, {n} installed client{}",
                self.site_ceiling,
                if n == 1 { "" } else { "s" }
            )
        } else {
            match &self.problem {
                Some(p) => format!("agent seat: off ({p})"),
                None => "agent seat: off".into(),
            }
        }
    }

    /// The setting's facts, for a run log entry's `data` and the `seat.setting`
    /// event: never a fingerprint or the password hash. `by` is null: the setting
    /// is no client's command.
    pub fn facts(&self) -> Value {
        let mut m = Map::new();
        m.insert("action".into(), "seat_setting".into());
        m.insert("enabled".into(), self.enabled.into());
        m.insert("site_ceiling".into(), self.site_ceiling.into());
        m.insert("clients".into(), self.clients.len().into());
        m.insert("problem".into(), json!(self.problem));
        m.insert("by".into(), Value::Null);
        Value::Object(m)
    }
}

/// The setting as the service last read it, shared with every run's record
/// (`crate::record::RecordOptions::seat`), and the folder it is read from.
#[derive(Clone, Default)]
pub struct SeatLive(Arc<Live>);

#[derive(Default)]
struct Live {
    summary: RwLock<SeatSummary>,
    folder: std::sync::OnceLock<PathBuf>,
    /// The identities of the folder and of each entry in it, as last listed
    /// ([`SeatLive::refresh_identities`]); `None` when the folder is there but
    /// could not be listed in full, and the guard refuses every path.
    identities: RwLock<Option<Vec<FileId>>>,
    /// Told of each change ([`SeatLive::subscribe`]): the open run records.
    subscribers: std::sync::Mutex<Vec<(u64, Subscriber)>>,
    next_subscriber: std::sync::atomic::AtomicU64,
}

type Subscriber = Arc<dyn Fn(&SeatSummary) + Send + Sync>;

/// A subscription to the setting's changes; dropping it ends it.
pub struct SeatWatch {
    live: std::sync::Weak<Live>,
    id: u64,
}

impl Drop for SeatWatch {
    fn drop(&mut self) {
        if let Some(live) = self.live.upgrade() {
            let mut subs = match live.subscribers.lock() {
                Ok(s) => s,
                Err(p) => p.into_inner(),
            };
            subs.retain(|(id, _)| *id != self.id);
        }
    }
}

impl SeatLive {
    pub fn new() -> SeatLive {
        SeatLive::default()
    }

    pub fn get(&self) -> SeatSummary {
        match self.0.summary.read() {
            Ok(s) => s.clone(),
            Err(p) => p.into_inner().clone(),
        }
    }

    /// Take `summary` as the setting now; when it differs from the one before,
    /// tell every subscriber.
    pub fn set(&self, summary: SeatSummary) {
        let changed = {
            let mut s = match self.0.summary.write() {
                Ok(s) => s,
                Err(p) => p.into_inner(),
            };
            let changed = *s != summary;
            *s = summary.clone();
            changed
        };
        if changed {
            let subs: Vec<Subscriber> = match self.0.subscribers.lock() {
                Ok(s) => s.iter().map(|(_, f)| f.clone()).collect(),
                Err(p) => p.into_inner().iter().map(|(_, f)| f.clone()).collect(),
            };
            for f in subs {
                f(&summary);
            }
        }
    }

    /// Call `f` with the setting at each change from now until the returned watch
    /// is dropped (a run's record holds one while it is open).
    pub fn subscribe(&self, f: impl Fn(&SeatSummary) + Send + Sync + 'static) -> SeatWatch {
        let id = self
            .0
            .next_subscriber
            .fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        let mut subs = match self.0.subscribers.lock() {
            Ok(s) => s,
            Err(p) => p.into_inner(),
        };
        subs.push((id, Arc::new(f)));
        SeatWatch {
            live: Arc::downgrade(&self.0),
            id,
        }
    }

    /// Name the folder the setting is read from (once; later calls change nothing),
    /// and list what is in it.
    pub fn set_folder(&self, dir: &Path) {
        let _ = self
            .0
            .folder
            .set(std::fs::canonicalize(dir).unwrap_or_else(|_| dir.to_owned()));
        self.refresh_identities();
    }

    /// List the folder again: its identity and each entry's, so a path that reaches
    /// them by another name (a firmlink, a hard link, another mount of the same
    /// volume) is known by what it is. The watch does this on every pass.
    pub fn refresh_identities(&self) {
        let Some(dir) = self.0.folder.get() else {
            return;
        };
        let ids = identities_in(dir);
        match self.0.identities.write() {
            Ok(mut v) => *v = ids,
            Err(p) => *p.into_inner() = ids,
        }
    }

    fn identities(&self) -> Option<Vec<FileId>> {
        match self.0.identities.read() {
            Ok(v) => v.clone(),
            Err(p) => p.into_inner().clone(),
        }
    }

    /// Whether `text`, read as a path, reaches the setting's folder or anything in
    /// it. No protocol method reads or writes there: not the setting, its password
    /// or audit file, or the station's key. Blocking (it examines the file
    /// system): the service runs it off its async threads. Four passes, any one
    /// of which refuses:
    ///
    /// 1. On Windows, a path in a namespace the guard does not follow: a share
    ///    (`\\localhost\C$\...`) or a device or verbatim path (`\\?\...`,
    ///    `\\.\...`, `\??\...`), refused outright.
    /// 2. The path as written, and its longest existing part resolved (links and
    ///    `..` followed), against the folder's name.
    /// 3. A descriptor or process path (`/dev/fd/...`, `/dev/stdin`, `/proc/...`),
    ///    which names an open file rather than a place.
    /// 4. The identity of the path and of each existing folder above it, against
    ///    the folder's and its entries' ([`FileId`]): a hard link, a firmlink, a
    ///    junction or another mount of the volume is known by what it is. A path
    ///    that exists but cannot be examined (no permission, say) is refused, and
    ///    so is every path while the folder cannot be listed.
    pub fn guards(&self, text: &str) -> bool {
        let Some(dir) = self.0.folder.get() else {
            return false;
        };
        if cfg!(windows) && names_a_namespace(text) {
            return true;
        }
        let path = Path::new(text);
        // The longest part of the path that exists, resolved; the rest as written.
        let mut head = path.to_path_buf();
        let mut tail = Vec::new();
        let resolved = loop {
            if let Ok(c) = std::fs::canonicalize(&head) {
                break Some(c);
            }
            match (head.file_name().map(|n| n.to_owned()), head.parent()) {
                (Some(name), Some(parent)) => {
                    tail.push(name);
                    head = parent.to_path_buf();
                }
                _ => break None,
            }
        };
        let full = match resolved {
            Some(mut c) => {
                for part in tail.iter().rev() {
                    c.push(part);
                }
                c
            }
            None => path.to_path_buf(),
        };
        if full.starts_with(dir) || path.starts_with(dir) {
            return true;
        }
        if names_a_descriptor(path) || names_a_descriptor(&full) {
            return true;
        }
        let Some(ids) = self.identities() else {
            return true;
        };
        let abs = if path.is_absolute() {
            path.to_path_buf()
        } else {
            match std::env::current_dir() {
                Ok(c) => c.join(path),
                Err(_) => return true,
            }
        };
        reaches_by_identity(&abs, &ids, file_id)
    }
}

/// Whether `text` could name a file, so the guard must look at it: it has a
/// separator (`/`, or `\` and a drive's `:` for Windows), or begins with `.` or
/// `~`, or has a dot in it (`seat.json`). A plain word (`random`, `Walker`, a
/// note) is not looked at. Such a word resolves against the service's working
/// folder, which only an administrator could fill with a link into the seat
/// folder.
pub fn looks_like_a_path(text: &str) -> bool {
    text.contains(['/', '\\', ':', '.']) || text.starts_with('~')
}

/// A Windows path in a namespace the guard does not follow: two separators first
/// (a share, `\\host\share`, which reaches this machine's own folders through
/// `\\localhost\C$`; a device or verbatim path, `\\.\` or `\\?\`, with
/// `\\?\GLOBALROOT\` among them) or the object manager's `\??\`. Either
/// separator counts, as Windows takes both.
pub fn names_a_namespace(text: &str) -> bool {
    let sep = |c: char| c == '\\' || c == '/';
    let mut c = text.chars();
    match (c.next(), c.next(), c.next(), c.next()) {
        (Some(a), Some(b), _, _) if sep(a) && sep(b) => true,
        (Some(a), Some('?'), Some('?'), Some(d)) => sep(a) && sep(d),
        _ => false,
    }
}

/// A descriptor or process path: `/dev/fd/...`, `/dev/stdin` (and out, err), or
/// anything under `/proc` (`/proc/self/fd/...`, `/proc/<pid>/root/...`).
fn names_a_descriptor(path: &Path) -> bool {
    let dev_fd = Path::new("/dev/fd");
    path.starts_with(dev_fd)
        || path.starts_with("/proc")
        || ["/dev/stdin", "/dev/stdout", "/dev/stderr"]
            .iter()
            .any(|p| path == Path::new(p))
}

/// What a file is, whatever name it is reached by: (device, inode) on Unix; on
/// Windows (volume serial number, file index), read through
/// `hertzforge_capture::winsec::file_id`.
pub type FileId = (u64, u64);

/// The identity of the file or folder at `path`, links followed.
fn file_id(path: &Path) -> std::io::Result<FileId> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        std::fs::metadata(path).map(|m| (m.dev(), m.ino()))
    }
    #[cfg(windows)]
    {
        hertzforge_capture::winsec::file_id(path, true)
    }
    #[cfg(not(any(unix, windows)))]
    {
        let _ = path;
        Err(std::io::ErrorKind::Unsupported.into())
    }
}

/// The identity of the entry at `path`, a link itself and not what it names (a
/// link in the folder is not the file it names).
fn entry_id(path: &Path) -> std::io::Result<FileId> {
    #[cfg(unix)]
    {
        use std::os::unix::fs::MetadataExt;
        std::fs::symlink_metadata(path).map(|m| (m.dev(), m.ino()))
    }
    #[cfg(windows)]
    {
        hertzforge_capture::winsec::file_id(path, false)
    }
    #[cfg(not(any(unix, windows)))]
    {
        let _ = path;
        Err(std::io::ErrorKind::Unsupported.into())
    }
}

/// The identities of `dir` and of each entry in it. Empty when the folder is not
/// there; `None` when it is but it or an entry could not be examined (an entry
/// gone between the listing and the look, a file just renamed into place, is
/// passed over, and so is one this process is not allowed to open).
fn identities_in(dir: &Path) -> Option<Vec<FileId>> {
    if cfg!(not(any(unix, windows))) {
        return Some(Vec::new());
    }
    let entries = std::fs::read_dir(dir).map(|e| e.map(|e| e.map(|e| e.path())));
    identities_from(dir, entries, file_id, entry_id)
}

/// [`identities_in`] from a listing and the two lookups, which tests stand in for.
fn identities_from<I>(
    dir: &Path,
    listing: std::io::Result<I>,
    id_of: impl Fn(&Path) -> std::io::Result<FileId>,
    entry_of: impl Fn(&Path) -> std::io::Result<FileId>,
) -> Option<Vec<FileId>>
where
    I: Iterator<Item = std::io::Result<PathBuf>>,
{
    use std::io::ErrorKind::NotFound;
    let mut out = Vec::new();
    match id_of(dir) {
        Ok(id) => out.push(id),
        Err(e) if e.kind() == NotFound => return Some(out),
        Err(_) => return None,
    }
    for entry in listing.ok()? {
        match entry_of(&entry.ok()?) {
            Ok(id) => out.push(id),
            Err(e) if e.kind() == NotFound => {}
            // An entry this process may not even open to read its attributes (on
            // Windows, the admin password file to a service not run as an
            // administrator) is one no method of this process can read or write by
            // any name: every other name of it carries the same access list, and
            // `reaches_by_identity` refuses a path it cannot examine. Passed over,
            // so that one locked file does not refuse every path.
            Err(e) if e.kind() == std::io::ErrorKind::PermissionDenied => {}
            Err(_) => return None,
        }
    }
    Some(out)
}

/// Whether the absolute `path`, or a folder above it, is the seat folder or one
/// of its entries by identity (`id_of`, links followed). Paths that cannot name a
/// file (no such file, too long a name) reach nothing; a path that cannot be
/// examined for any other reason (no permission, a loop of links, a device that
/// has no identity) is taken to reach the folder.
fn reaches_by_identity(
    path: &Path,
    ids: &[FileId],
    id_of: impl Fn(&Path) -> std::io::Result<FileId>,
) -> bool {
    use std::io::ErrorKind;
    if ids.is_empty() {
        return false;
    }
    let mut at = Some(path);
    while let Some(p) = at {
        match id_of(p) {
            Ok(id) if ids.contains(&id) => return true,
            Ok(_) => {}
            Err(e)
                if matches!(
                    e.kind(),
                    ErrorKind::NotFound
                        | ErrorKind::NotADirectory
                        | ErrorKind::InvalidFilename
                        | ErrorKind::InvalidInput
                ) => {}
            Err(_) => return true,
        }
        at = p.parent();
    }
    false
}

impl std::fmt::Debug for SeatLive {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_tuple("SeatLive").field(&self.get()).finish()
    }
}

// Two handles are equal when they share one setting.
impl PartialEq for SeatLive {
    fn eq(&self, other: &Self) -> bool {
        Arc::ptr_eq(&self.0, &other.0)
    }
}

/// Write `bytes` to `path` through a temporary file in the same folder and a
/// rename, so a reader sees the old file or the new one whole. On Unix the file has
/// mode `mode`.
pub fn write_atomic(path: &Path, bytes: &[u8], mode: u32) -> std::io::Result<()> {
    write_atomic_as(path, bytes, mode, None)
}

/// [`write_atomic`], and on Windows the owner and protected access list `sddl`
/// names, given to the temporary file before anything is written to it.
fn write_atomic_as(
    path: &Path,
    bytes: &[u8],
    mode: u32,
    sddl: Option<&str>,
) -> std::io::Result<()> {
    let dir = path.parent().unwrap_or(Path::new("."));
    let tmp = dir.join(format!(
        ".{}.{}.tmp",
        path.file_name().and_then(|n| n.to_str()).unwrap_or("seat"),
        std::process::id()
    ));
    let _ = std::fs::remove_file(&tmp);
    let mut opts = std::fs::OpenOptions::new();
    opts.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(mode);
    }
    #[cfg(not(unix))]
    let _ = mode;
    let result = (|| {
        let mut f = opts.open(&tmp)?;
        #[cfg(windows)]
        if let Some(sddl) = sddl {
            hertzforge_capture::winsec::set(&tmp, sddl)?;
        }
        #[cfg(not(windows))]
        let _ = sddl;
        f.write_all(bytes)?;
        f.sync_all()?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&tmp, std::fs::Permissions::from_mode(mode))?;
        }
        std::fs::rename(&tmp, path)
    })();
    if result.is_err() {
        let _ = std::fs::remove_file(&tmp);
    }
    result
}

/// Write the setting file (mode 0644: the service reads it as any user; on Windows
/// [`crate::seat_acl::FILE_SDDL`]).
pub fn write(paths: &SeatPaths, setting: &Setting) -> std::io::Result<()> {
    let mut text = serde_json::to_string_pretty(&setting.to_json())?;
    text.push('\n');
    write_public(&paths.file(), text.as_bytes())
}

/// [`write_atomic`] for a file the service reads as any user: mode 0644, and on
/// Windows owned by Administrators with [`crate::seat_acl::FILE_SDDL`].
pub fn write_public(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    write_atomic_as(path, bytes, 0o644, Some(crate::seat_acl::FILE_SDDL))
}

/// `unix` seconds as `YYYY-MM-DDTHH:MM:SSZ`.
pub fn utc_iso(unix: f64) -> String {
    let s = crate::random::record::utc_stamp(unix);
    format!(
        "{}-{}-{}T{}:{}:{}Z",
        &s[0..4],
        &s[4..6],
        &s[6..8],
        &s[9..11],
        &s[11..13],
        &s[13..15]
    )
}

/// Append one line to the audit file: the UTC time, the OS account and the change,
/// separated by tabs. The file is only ever opened to append.
pub fn append_audit(paths: &SeatPaths, account: &str, change: &str) -> std::io::Result<()> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0);
    let clean = |s: &str| s.replace(['\t', '\n', '\r'], " ");
    let line = format!("{}\t{}\t{}\n", utc_iso(now), clean(account), clean(change));
    let mut opts = std::fs::OpenOptions::new();
    opts.append(true).create(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o644);
    }
    let mut f = opts.open(paths.audit())?;
    f.write_all(line.as_bytes())?;
    f.sync_all()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(tag: &str) -> PathBuf {
        let dir = crate::temp_folder::removed_after(std::env::temp_dir().join(format!(
            "sds-seat-unit-{tag}-{}-{}",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        )));
        std::fs::create_dir_all(&dir).unwrap();
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
        }
        dir
    }

    fn on(paths: &SeatPaths) -> Setting {
        let s = Setting {
            enabled: true,
            site_ceiling: 2,
            clients: vec![InstalledClient {
                name: "bench box".into(),
                sha256: "ab".repeat(32),
                ceiling: 1,
            }],
            password_set: true,
            ..Setting::default()
        };
        write(paths, &s).unwrap();
        write_password(paths, &hash_password("a long admin password").unwrap()).unwrap();
        s
    }

    #[test]
    fn no_file_is_off() {
        let dir = scratch("none");
        let paths = SeatPaths::for_tests(&dir);
        assert_eq!(read(&paths).unwrap(), None);
        let s = SeatSummary::of(read(&paths));
        assert!(!s.enabled);
        assert_eq!(s.site_ceiling, 0);
        assert_eq!(s.problem, None);
        assert_eq!(s.words(), "agent seat: off");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn a_good_file_is_on_and_round_trips() {
        let dir = scratch("good");
        if let Err(why) = secure_test_folder(&dir) {
            eprintln!("skipped: {why}");
            return;
        }
        let paths = SeatPaths::for_tests(&dir);
        let s = on(&paths);
        assert_eq!(read(&paths).unwrap(), Some(s.clone()));
        let summary = SeatSummary::of(read(&paths));
        assert!(summary.enabled);
        assert_eq!(summary.site_ceiling, 2);
        assert_eq!(summary.clients.len(), 1);
        assert_eq!(
            summary.words(),
            "agent seat: on, site ceiling 2, 1 installed client"
        );
        let facts = summary.facts().to_string();
        assert!(!facts.contains(&"ab".repeat(32)), "no fingerprint: {facts}");
        assert!(!facts.contains("argon2"), "no hash: {facts}");
        let text = std::fs::read_to_string(paths.file()).unwrap();
        assert!(
            !text.contains("argon2"),
            "the setting file holds no hash: {text}"
        );
        assert!(read_password(&paths)
            .unwrap()
            .unwrap()
            .starts_with("$argon2id$"));
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            let mode = std::fs::metadata(paths.password())
                .unwrap()
                .permissions()
                .mode();
            assert_eq!(
                mode & 0o777,
                0o600,
                "the password file is its owner's alone"
            );
        }
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[test]
    fn enabled_without_a_password_hash_is_refused() {
        let dir = scratch("nohash");
        if let Err(why) = secure_test_folder(&dir) {
            eprintln!("skipped: {why}");
            return;
        }
        let paths = SeatPaths::for_tests(&dir);
        let s = Setting {
            enabled: true,
            site_ceiling: 3,
            ..Setting::default()
        };
        write(&paths, &s).unwrap();
        let summary = SeatSummary::of(read(&paths));
        assert!(!summary.enabled, "{summary:?}");
        assert_eq!(summary.site_ceiling, 0);
        assert!(summary.problem.unwrap().contains("no admin password"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_password_file_others_can_read_or_write_is_refused() {
        use std::os::unix::fs::PermissionsExt;
        for (mode, word) in [
            (0o640, "can be read by its group or by others"),
            (0o604, "can be read by its group or by others"),
            (0o620, "can be written by its group or by others"),
        ] {
            let dir = scratch("pwmode");
            let paths = SeatPaths::for_tests(&dir);
            on(&paths);
            std::fs::set_permissions(paths.password(), std::fs::Permissions::from_mode(mode))
                .unwrap();
            let why = read(&paths).unwrap_err();
            assert!(
                why.contains(word) && why.contains("password file"),
                "{mode:o}: {why}"
            );
            assert!(!SeatSummary::of(read(&paths)).enabled);
            assert!(read_password(&paths).is_err());
            std::fs::remove_dir_all(dir).unwrap();
        }
        // Not a hash, or a link: refused too.
        let dir = scratch("pwbad");
        let paths = SeatPaths::for_tests(&dir);
        on(&paths);
        write_atomic(&paths.password(), b"plain text\n", 0o600).unwrap();
        assert!(read_password(&paths)
            .unwrap_err()
            .contains("no Argon2id hash"));
        std::fs::remove_file(paths.password()).unwrap();
        std::os::unix::fs::symlink(paths.file(), paths.password()).unwrap();
        assert!(read(&paths).unwrap_err().contains("not a plain file"));
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_file_others_can_write_is_refused() {
        use std::os::unix::fs::PermissionsExt;
        for mode in [0o664, 0o646, 0o666] {
            let dir = scratch("mode");
            let paths = SeatPaths::for_tests(&dir);
            on(&paths);
            std::fs::set_permissions(paths.file(), std::fs::Permissions::from_mode(mode)).unwrap();
            let why = read(&paths).unwrap_err();
            assert!(
                why.contains("can be written by its group or by others"),
                "{why}"
            );
            assert!(!SeatSummary::of(read(&paths)).enabled);
            std::fs::remove_dir_all(dir).unwrap();
        }
    }

    #[cfg(unix)]
    #[test]
    fn a_folder_others_can_write_is_refused() {
        use std::os::unix::fs::PermissionsExt;
        let dir = scratch("dirmode");
        let paths = SeatPaths::for_tests(&dir);
        on(&paths);
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777)).unwrap();
        let why = read(&paths).unwrap_err();
        assert!(why.contains("folder"), "{why}");
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_file_not_owned_by_root_is_refused() {
        use std::os::unix::fs::MetadataExt;
        let dir = scratch("owner");
        let mine = std::fs::metadata(&dir).unwrap().uid();
        assert_ne!(mine, 0, "the test runs as a user who is not root");
        // The system rule: root alone. The file and folder are the test user's.
        let paths = SeatPaths::for_tests_owned_by(&dir, vec![0]);
        on(&SeatPaths::for_tests(&dir));
        let why = read(&paths).unwrap_err();
        assert!(why.contains("not by root"), "{why}");
        assert!(!SeatSummary::of(read(&paths)).enabled);
        assert!(SeatPaths::system().owners == vec![0]);
        std::fs::remove_dir_all(dir).unwrap();
    }

    #[cfg(unix)]
    #[test]
    fn a_link_is_refused() {
        let dir = scratch("link");
        let elsewhere = scratch("link-target");
        let paths = SeatPaths::for_tests(&dir);
        on(&SeatPaths::for_tests(&elsewhere));
        std::os::unix::fs::symlink(elsewhere.join(FILE), paths.file()).unwrap();
        let why = read(&paths).unwrap_err();
        assert!(why.contains("not a plain file"), "{why}");
        std::fs::remove_dir_all(dir).unwrap();
        std::fs::remove_dir_all(elsewhere).unwrap();
    }

    #[test]
    fn a_malformed_or_padded_file_is_refused() {
        let good = Setting::default().to_json();
        type Edit = Box<dyn Fn(&mut Value)>;
        let cases: Vec<(&str, Edit)> = vec![
            ("version", Box::new(|v| v["version"] = json!(2))),
            ("does not read", Box::new(|v| v["extra"] = json!(true))),
            ("site_ceiling", Box::new(|v| v["site_ceiling"] = json!(4))),
            ("listen", Box::new(|v| v["listen"] = json!("nowhere"))),
            ("enabled", Box::new(|v| v["enabled"] = json!("yes"))),
            (
                "sha256",
                Box::new(|v| {
                    v["clients"] = json!([{"name": "a", "sha256": "AB".repeat(32), "ceiling": 0}])
                }),
            ),
            (
                "ceiling",
                Box::new(|v| {
                    v["clients"] = json!([{"name": "a", "sha256": "ab".repeat(32), "ceiling": 9}])
                }),
            ),
            (
                "twice",
                Box::new(|v| {
                    v["clients"] = json!([
                        {"name": "a", "sha256": "ab".repeat(32), "ceiling": 0},
                        {"name": "b", "sha256": "ab".repeat(32), "ceiling": 0}
                    ])
                }),
            ),
            // The hash lives in its own file: the setting file may not carry one.
            (
                "does not read",
                Box::new(|v| {
                    v["admin_password"] =
                        json!("$argon2id$v=19$m=16,t=2,p=1$c2FsdHNhbHQ$aGFzaGhhc2hoYXNo")
                }),
            ),
        ];
        for (word, change) in cases {
            let mut v = good.clone();
            change(&mut v);
            let why = Setting::parse(&v.to_string()).unwrap_err();
            assert!(why.contains(word), "{word}: {why}");
        }
        assert!(Setting::parse(&good.to_string()).is_ok());
    }

    /// The guard knows the folder by what it is, not by its name alone.
    #[cfg(unix)]
    #[test]
    fn the_folder_guard_follows_identity_not_names() {
        use std::os::unix::fs::PermissionsExt;
        let dir = std::fs::canonicalize(scratch("guard")).unwrap();
        let paths = SeatPaths::for_tests(&dir);
        on(&paths);
        let live = SeatLive::new();
        live.set_folder(&dir);
        let s = |p: &Path| p.display().to_string();

        // Names: the folder, its files, a file not there yet, `..` and a link.
        assert!(live.guards(&s(&paths.file())));
        assert!(live.guards(&s(&dir.join("new.json"))));
        let other = std::fs::canonicalize(scratch("guard-other")).unwrap();
        assert!(live.guards(&s(&other
            .join("..")
            .join(dir.file_name().unwrap())
            .join(KEY))));
        std::os::unix::fs::symlink(&dir, other.join("door")).unwrap();
        assert!(live.guards(&s(&other.join("door").join(FILE))));

        // A hard link elsewhere to the setting file: the same file.
        std::fs::hard_link(paths.file(), other.join("copy.json")).unwrap();
        assert!(live.guards(&s(&other.join("copy.json"))));

        // macOS: the same folder through the data volume's firmlink.
        let firm = Path::new("/System/Volumes/Data").join(dir.strip_prefix("/").unwrap());
        if cfg!(target_os = "macos") {
            assert!(
                firm.exists(),
                "macOS has the data volume: {}",
                firm.display()
            );
            assert!(live.guards(&s(&firm)), "the folder by its firmlink");
            assert!(live.guards(&s(&firm.join(FILE))), "a file by the firmlink");
            assert!(live.guards(&s(&firm.join(KEY))), "the key by the firmlink");
            assert!(
                live.guards(&s(&firm.join("new.json"))),
                "a new file by the firmlink"
            );
        }

        // An open file by its descriptor, and the standard streams.
        let open = std::fs::File::open(paths.file()).unwrap();
        use std::os::fd::AsRawFd;
        assert!(live.guards(&format!("/dev/fd/{}", open.as_raw_fd())));
        assert!(live.guards("/dev/stdin"));
        assert!(live.guards(&format!("/proc/self/fd/{}", open.as_raw_fd())));
        drop(open);

        // A path that cannot be examined is refused.
        let locked = other.join("locked");
        std::fs::create_dir(&locked).unwrap();
        std::fs::write(locked.join("x.json"), "{}").unwrap();
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o000)).unwrap();
        let examined = std::fs::metadata(locked.join("x.json")).is_ok();
        if !examined {
            assert!(live.guards(&s(&locked.join("x.json"))));
        }
        std::fs::set_permissions(&locked, std::fs::Permissions::from_mode(0o755)).unwrap();

        // What is not a path into the folder passes: words, long text, other files.
        assert!(!live.guards("random"));
        assert!(!live.guards("Walker"));
        assert!(!live.guards(&"a long note ".repeat(40)));
        assert!(!live.guards(&s(&other.join("profile.csv"))));
        assert!(!live.guards(&s(&other)));
        assert!(!live.guards("/tmp"));
        std::fs::remove_dir_all(dir).unwrap();
        std::fs::remove_dir_all(other).unwrap();
    }

    /// The identity walk, with the file system stood in for: any name whose
    /// identity, or whose folder's, is the seat folder's or an entry's is reached;
    /// a name that is not there reaches nothing; one that cannot be examined is
    /// taken to reach it. The same code reads (device, inode) on Unix and (volume
    /// serial, file index) on Windows.
    #[test]
    fn the_identity_walk_compares_what_files_are() {
        use std::collections::HashMap;
        use std::io::{Error, ErrorKind};
        let root = std::env::temp_dir();
        let seat = (7, 100);
        let file = (7, 101);
        let ids = vec![seat, file];
        let mut fs: HashMap<PathBuf, Result<FileId, ErrorKind>> = HashMap::new();
        fs.insert(root.clone(), Ok((7, 1)));
        fs.insert(root.join("share"), Ok((7, 2)));
        fs.insert(root.join("share").join("hardlink"), Ok(file));
        fs.insert(root.join("junction"), Ok(seat));
        fs.insert(root.join("other.csv"), Ok((7, 3)));
        fs.insert(root.join("locked"), Err(ErrorKind::PermissionDenied));
        fs.insert(root.join("device"), Err(ErrorKind::Unsupported));
        fs.insert(
            root.join("other.csv").join("x"),
            Err(ErrorKind::NotADirectory),
        );
        fs.insert(root.join("same serial"), Ok((8, 100)));
        let lookup = |p: &Path| -> std::io::Result<FileId> {
            match fs.get(p) {
                Some(Ok(id)) => Ok(*id),
                Some(Err(k)) => Err(Error::from(*k)),
                None => Err(ErrorKind::NotFound.into()),
            }
        };
        let reach = |p: PathBuf| reaches_by_identity(&p, &ids, lookup);
        assert!(reach(root.join("share").join("hardlink")), "a hard link");
        assert!(reach(root.join("junction")), "the folder by another name");
        assert!(
            reach(root.join("junction").join("new.json")),
            "a new file there"
        );
        assert!(reach(root.join("locked").join("x")), "cannot tell: refused");
        assert!(reach(root.join("device")), "no identity: refused");
        assert!(!reach(root.join("other.csv")));
        assert!(!reach(root.join("other.csv").join("x")));
        assert!(!reach(root.join("share").join("nothing").join("here")));
        assert!(!reach(root.join("same serial")), "both halves must agree");
        assert!(!reaches_by_identity(&root.join("junction"), &[], lookup));
    }

    /// The folder's listing: it and each entry, entries gone meanwhile or not open
    /// to this process passed over; nothing when there is no folder; and `None`
    /// (refuse every path) when the folder cannot be examined, an entry fails any
    /// other way, or the listing fails.
    #[test]
    fn the_folder_listing_fails_closed() {
        use std::io::{Error, ErrorKind};
        let dir = std::env::temp_dir().join("seat");
        let ok = |id: FileId| move |_: &Path| -> std::io::Result<FileId> { Ok(id) };
        let fail =
            |k: ErrorKind| move |_: &Path| -> std::io::Result<FileId> { Err(Error::from(k)) };
        let list =
            |names: &[&str]| -> std::io::Result<std::vec::IntoIter<std::io::Result<PathBuf>>> {
                Ok(names
                    .iter()
                    .map(|n| Ok(dir.join(n)))
                    .collect::<Vec<_>>()
                    .into_iter())
            };
        let entry = |p: &Path| -> std::io::Result<FileId> {
            match p.file_name().and_then(|n| n.to_str()) {
                Some("seat.json") => Ok((1, 2)),
                Some("gone") => Err(ErrorKind::NotFound.into()),
                Some("locked") => Err(ErrorKind::PermissionDenied.into()),
                _ => Ok((1, 9)),
            }
        };
        assert_eq!(
            identities_from(&dir, list(&["seat.json", "gone"]), ok((1, 1)), entry),
            Some(vec![(1, 1), (1, 2)])
        );
        assert_eq!(
            identities_from(&dir, list(&[]), fail(ErrorKind::NotFound), entry),
            Some(vec![])
        );
        assert_eq!(
            identities_from(&dir, list(&[]), fail(ErrorKind::PermissionDenied), entry),
            None
        );
        // An entry this process may not open is passed over: no name of it is
        // open to this process either (the guard refuses a path it cannot examine).
        assert_eq!(
            identities_from(&dir, list(&["seat.json", "locked"]), ok((1, 1)), entry),
            Some(vec![(1, 1), (1, 2)])
        );
        let broken: std::io::Result<std::vec::IntoIter<std::io::Result<PathBuf>>> =
            Err(ErrorKind::PermissionDenied.into());
        assert_eq!(identities_from(&dir, broken, ok((1, 1)), entry), None);
        let bad_entry: std::io::Result<std::vec::IntoIter<std::io::Result<PathBuf>>> =
            Ok(vec![Err(ErrorKind::Other.into())].into_iter());
        assert_eq!(identities_from(&dir, bad_entry, ok((1, 1)), entry), None);
    }

    /// While the folder cannot be listed, the guard refuses every path.
    #[test]
    fn the_guard_refuses_every_path_while_the_folder_cannot_be_listed() {
        let dir = scratch("unlisted");
        let live = SeatLive::new();
        live.set_folder(&dir);
        let other = scratch("unlisted elsewhere")
            .join("profile.csv")
            .display()
            .to_string();
        assert!(!live.guards(&other));
        *live.0.identities.write().unwrap() = None;
        assert!(live.guards(&other));
    }

    /// The Windows forms refused outright: shares (the local disks by
    /// `\\localhost\C$`), device and verbatim paths, the object manager's, with
    /// either separator; and the ones that are not.
    #[test]
    fn windows_namespace_forms_are_known() {
        for refused in [
            r"\\localhost\C$\ProgramData\Hertzforge\seat.json",
            r"\\127.0.0.1\c$\ProgramData",
            r"\\?\C:\ProgramData\Hertzforge",
            r"\\?\GLOBALROOT\Device\HarddiskVolume3\ProgramData",
            r"\\.\C:\ProgramData",
            r"\??\C:\ProgramData",
            r"//localhost/C$/ProgramData",
            r"\/?/C:",
            r"/??/C:/ProgramData",
        ] {
            assert!(names_a_namespace(refused), "{refused}");
        }
        for passed in [
            r"C:\ProgramData\Hertzforge",
            r"\ProgramData",
            r"C:profile.csv",
            r"?",
            r"\?",
            "",
            "random",
        ] {
            assert!(!names_a_namespace(passed), "{passed}");
        }
    }

    /// Strings the guard looks at, and plain words it does not.
    #[test]
    fn only_strings_that_could_name_a_file_are_looked_at() {
        for path in [
            "/etc/x",
            "seat.json",
            "..",
            ".",
            "~root",
            r"C:\x",
            r"C:x",
            r"a\b",
            "dir/",
        ] {
            assert!(looks_like_a_path(path), "{path}");
        }
        for word in ["random", "Walker", "ramp_plateau", "a long note", "", "40"] {
            assert!(!looks_like_a_path(word), "{word}");
        }
    }

    #[test]
    fn subscribers_hear_each_change_until_they_drop_the_watch() {
        let live = SeatLive::new();
        let heard = Arc::new(std::sync::Mutex::new(Vec::new()));
        let h = heard.clone();
        let watch = live.subscribe(move |s| h.lock().unwrap().push(s.site_ceiling));
        let on = |n| SeatSummary {
            enabled: true,
            site_ceiling: n,
            ..SeatSummary::default()
        };
        live.set(on(1));
        live.set(on(1));
        live.set(on(2));
        drop(watch);
        live.set(on(3));
        assert_eq!(
            *heard.lock().unwrap(),
            vec![1, 2],
            "changes only, until dropped"
        );
    }

    #[test]
    fn the_password_check() {
        let hash = hash_password("correct horse battery").unwrap();
        assert!(hash.starts_with("$argon2id$"), "{hash}");
        assert!(verify_password(&hash, "correct horse battery"));
        assert!(!verify_password(&hash, "correct horse batterz"));
        assert!(!verify_password(&hash, ""));
        assert!(!verify_password("not a hash", "correct horse battery"));
        // A second hash of the same password has its own salt.
        assert_ne!(hash, hash_password("correct horse battery").unwrap());
    }

    #[test]
    fn fingerprints() {
        assert_eq!(
            fingerprint(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        let colons = "BA:78:16:BF:8F:01:CF:EA:41:41:40:DE:5D:AE:22:23:B0:03:61:A3:96:17:7A:9C:\
                      B4:10:FF:61:F2:00:15:AD";
        assert_eq!(normalize_fingerprint(colons).unwrap(), fingerprint(b"abc"));
        assert!(normalize_fingerprint("abc").is_err());
    }

    #[test]
    fn the_audit_file_only_grows() {
        let dir = scratch("audit");
        let paths = SeatPaths::for_tests(&dir);
        append_audit(&paths, "admin", "enabled").unwrap();
        append_audit(&paths, "admin\tx", "site ceiling 0 -> 2\nforged").unwrap();
        let text = std::fs::read_to_string(paths.audit()).unwrap();
        let lines: Vec<&str> = text.lines().collect();
        assert_eq!(lines.len(), 2, "{text}");
        assert!(lines[0].ends_with("\tadmin\tenabled"), "{}", lines[0]);
        assert_eq!(lines[1].split('\t').count(), 3, "{}", lines[1]);
        assert!(lines[0].as_bytes()[10] == b'T' && lines[0].as_bytes()[19] == b'Z');
        std::fs::remove_dir_all(dir).unwrap();
    }
}
