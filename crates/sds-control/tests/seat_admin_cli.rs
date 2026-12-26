//! `sds-control seat ...`, the station-side admin command (docs/agent-seat.md), run
//! on a folder of the test's own through the library (`seat_admin::run` with
//! `SeatPaths::for_tests`, the `seat-test-folder` feature) and a console that gives
//! the passwords. Nothing changes without the admin password; the first
//! `set-password` makes it; every change is written whole and audited in one line;
//! `status` never shows the password hash. The built binary itself reads only the
//! system folder, whatever its environment says.

use sds_control::seat_admin::{self, Console};
use sds_control::seat_setting::{self as seat, SeatPaths, SeatSummary};
use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::process::Command;

/// What `openssl req -new` and `openssl x509 -req` make on a Mac.
const VERSION_1: &str = "\
-----BEGIN CERTIFICATE-----
MIIB/TCCAaUCCQD3R7rBsG8OlTAJBgcqhkjOPQQBMA0xCzAJBgNVBAMMAnYxMCAX
DTI2MTIyNjIzMDEwMVoYDzIxMjYxMjAyMjMwMTAxWjANMQswCQYDVQQDDAJ2MTCC
AUswggEDBgcqhkjOPQIBMIH3AgEBMCwGByqGSM49AQECIQD/////AAAAAQAAAAAA
AAAAAAAAAP///////////////zBbBCD/////AAAAAQAAAAAAAAAAAAAAAP//////
/////////AQgWsY12Ko6k+ez671VdpiGvGUdBrDMU7D2O848PifSYEsDFQDEnTYI
hucEk2pmeOETnSa3gZ9+kARBBGsX0fLhLEJH+Lzm5WOkQPJ3A32BLeszoPShOUXY
mMKWT+NC4v4af5uO5+tKfA+eFivOM1drMV7Oy7ZAaDe/UfUCIQD/////AAAAAP//
////////vOb6racXnoTzucrC/GMlUQIBAQNCAAQ4j1VSjpM6OPWGPgeVOd++QpvZ
z/FCuLWR8YfFO0ztyt8o+0rdjXDDENoyXWhrS5pTu3a3e5SaopM9jvSUhtKSMAkG
ByqGSM49BAEDRwAwRAIgfUka4uVmrY5IuxXoJr6qRnZEqsIzIOLJVs+RgxDs1GkC
IGyzntZmYwBZjZQZcZs94H3zzD6qJeAhfnZYfi36ifw6
-----END CERTIFICATE-----
";
const PASSWORD: &str = "a long admin password";

struct Out {
    code: i32,
    stdout: String,
    stderr: String,
}

/// The person at the terminal: the passwords they type, in turn.
struct Typed(VecDeque<String>);

impl Console for Typed {
    fn password(&mut self, _prompt: &str) -> Result<String, String> {
        self.0
            .pop_front()
            .ok_or_else(|| "no password typed".to_owned())
    }
    fn account(&self) -> String {
        "test admin".into()
    }
}

fn seat_cmd(dir: &Path, args: &[&str], passwords: &[&str]) -> Out {
    let paths = SeatPaths::for_tests(dir);
    let args: Vec<String> = args.iter().map(|a| (*a).to_owned()).collect();
    let mut typed = Typed(passwords.iter().map(|p| (*p).to_owned()).collect());
    match seat_admin::run(&paths, &args, &mut typed) {
        Ok(stdout) => Out {
            code: 0,
            stdout,
            stderr: String::new(),
        },
        Err(stderr) => Out {
            code: 1,
            stdout: String::new(),
            stderr,
        },
    }
}

/// A folder of the test's own: `tag` keeps two tests apart, as the clock alone may
/// not (macOS reads it to the microsecond).
/// `None` (the test skipped, and why said) where it cannot be given a station
/// folder's rules (Windows, not elevated).
fn scratch(tag: &str) -> Option<PathBuf> {
    let dir = std::env::temp_dir().join(format!(
        "sds-seat-cli-{tag}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    if let Err(why) = seat::secure_test_folder(&dir) {
        eprintln!("skipped: {why}");
        let _ = std::fs::remove_dir_all(&dir);
        return None;
    }
    Some(dir)
}

fn audit_lines(paths: &SeatPaths) -> Vec<String> {
    std::fs::read_to_string(paths.audit())
        .unwrap_or_default()
        .lines()
        .map(str::to_owned)
        .collect()
}

#[test]
fn the_admin_command_changes_the_setting_only_with_the_password() {
    let Some(dir) = scratch("password") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);

    let o = seat_cmd(&dir, &["status"], &[]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    assert!(
        o.stdout.contains("Agent seat: off (no setting file)"),
        "{}",
        o.stdout
    );

    // Nothing before the password is set.
    let o = seat_cmd(&dir, &["enable"], &[PASSWORD]);
    assert_eq!(o.code, 1);
    assert!(
        o.stderr.contains("no Hertzforge admin password yet"),
        "{}",
        o.stderr
    );
    assert!(!paths.file().exists());

    let o = seat_cmd(&dir, &["set-password"], &["short", "short"]);
    assert_eq!(o.code, 1);
    assert!(o.stderr.contains("at least"), "{}", o.stderr);
    let o = seat_cmd(
        &dir,
        &["set-password"],
        &[PASSWORD, "another long password"],
    );
    assert_eq!(o.code, 1);
    assert!(o.stderr.contains("differ"), "{}", o.stderr);
    assert!(!paths.file().exists());

    let o = seat_cmd(&dir, &["set-password"], &[PASSWORD, PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    let s = seat::read(&paths).unwrap().expect("the file is there");
    assert!(!s.enabled);
    assert!(s.password_set);
    assert!(seat::verify_password(
        &seat::read_password(&paths).unwrap().unwrap(),
        PASSWORD
    ));
    assert!(!std::fs::read_to_string(paths.file())
        .unwrap()
        .contains("argon2"));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = |p: &Path| std::fs::metadata(p).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode(&paths.file()), 0o644);
        assert_eq!(mode(&paths.password()), 0o600);
    }

    // The wrong password changes nothing, and the refusal is audited.
    let before = std::fs::read(paths.file()).unwrap();
    let o = seat_cmd(&dir, &["enable"], &["not the password"]);
    assert_eq!(o.code, 1);
    assert!(
        o.stderr.contains("not the Hertzforge admin password"),
        "{}",
        o.stderr
    );
    assert_eq!(std::fs::read(paths.file()).unwrap(), before);
    assert!(!paths.cert().exists(), "no certificate made");

    // Enable: the station certificate is made and its fingerprint said.
    let o = seat_cmd(
        &dir,
        &["enable", "--listen", "127.0.0.1:18794"],
        &[PASSWORD],
    );
    assert_eq!(o.code, 0, "{}", o.stderr);
    let fp = sds_control::seat_admin::station_fingerprint(&paths).expect("a certificate");
    assert!(o.stdout.contains(&fp), "{}", o.stdout);
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(paths.key()).unwrap().permissions().mode();
        assert_eq!(mode & 0o777, 0o600, "the key is its owner's alone");
    }

    let o = seat_cmd(&dir, &["set-ceiling", "2"], &[PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    let o = seat_cmd(&dir, &["set-ceiling", "4"], &[PASSWORD]);
    assert_eq!(o.code, 1, "level 4 is refused before the password is asked");

    // A version 1 certificate, which the listener cannot read, is refused with what to run.
    let old = dir.join("old.pem");
    std::fs::write(&old, VERSION_1).unwrap();
    let o = seat_cmd(
        &dir,
        &["add-client", "old box", old.to_str().unwrap()],
        &[PASSWORD],
    );
    assert_eq!(o.code, 1);
    assert!(
        o.stderr.contains("version 3") && o.stderr.contains("openssl req -x509"),
        "{}",
        o.stderr
    );

    // A client from its certificate file.
    let made = rcgen::generate_simple_self_signed(vec!["bench box".into()]).unwrap();
    let pem = dir.join("bench.pem");
    std::fs::write(&pem, made.cert.pem()).unwrap();
    let client_fp = seat::fingerprint(made.cert.der());
    let o = seat_cmd(
        &dir,
        &[
            "add-client",
            "bench box",
            pem.to_str().unwrap(),
            "--ceiling",
            "1",
        ],
        &[PASSWORD],
    );
    assert_eq!(o.code, 0, "{}", o.stderr);
    let o = seat_cmd(&dir, &["add-client", "again", &client_fp], &[PASSWORD]);
    assert_eq!(o.code, 1, "the same certificate twice is refused");

    let summary = SeatSummary::of(seat::read(&paths));
    assert!(summary.enabled);
    assert_eq!(summary.site_ceiling, 2);
    assert_eq!(summary.listen.unwrap().to_string(), "127.0.0.1:18794");
    assert_eq!(summary.clients.len(), 1);
    assert_eq!(summary.clients[0].sha256, client_fp);
    assert_eq!(summary.clients[0].ceiling, 1);

    let o = seat_cmd(&dir, &["status"], &[]);
    assert_eq!(o.code, 0);
    assert!(o.stdout.contains("Agent seat: on"), "{}", o.stdout);
    assert!(
        o.stdout.contains(&client_fp) && o.stdout.contains(&fp),
        "{}",
        o.stdout
    );
    assert!(o.stdout.contains("Admin password: set"), "{}", o.stdout);
    assert!(!o.stdout.contains("argon2"), "status never shows the hash");

    let o = seat_cmd(&dir, &["remove-client", "bench box"], &[PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    let o = seat_cmd(&dir, &["disable"], &[PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    assert!(!SeatSummary::of(seat::read(&paths)).enabled);

    // Changing the password: the old one, then the new one twice.
    let o = seat_cmd(
        &dir,
        &["set-password"],
        &[
            PASSWORD,
            "the second long password",
            "the second long password",
        ],
    );
    assert_eq!(o.code, 0, "{}", o.stderr);
    let o = seat_cmd(&dir, &["enable"], &[PASSWORD]);
    assert_eq!(o.code, 1, "the old password no longer works");

    let lines = audit_lines(&paths);
    let changes: Vec<&str> = lines
        .iter()
        .map(|l| l.splitn(3, '\t').nth(2).unwrap())
        .collect();
    assert_eq!(
        changes,
        [
            "admin password set",
            "refused (enable): wrong admin password",
            "enabled, listening on 127.0.0.1:18794",
            "site ceiling 0 -> 2",
            &format!("client \"bench box\" added, ceiling 1, sha256 {client_fp}"),
            "client \"bench box\" removed",
            "disabled",
            "admin password changed",
            "refused (enable): wrong admin password",
        ],
        "{lines:?}"
    );
    for l in &lines {
        let f: Vec<&str> = l.split('\t').collect();
        assert_eq!(f.len(), 3, "{l}");
        assert!(f[0].len() == 20 && f[0].ends_with('Z'), "{l}");
        assert_eq!(f[1], "test admin", "{l}");
        assert!(!l.contains("argon2"), "{l}");
    }
    let _ = std::fs::remove_dir_all(&dir);
}

#[cfg(unix)]
#[test]
fn the_admin_command_will_not_change_a_setting_it_would_not_honour() {
    use std::os::unix::fs::PermissionsExt;
    let Some(dir) = scratch("honour") else {
        return;
    };
    let paths = SeatPaths::for_tests(&dir);
    let o = seat_cmd(&dir, &["set-password"], &[PASSWORD, PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    std::fs::set_permissions(paths.file(), std::fs::Permissions::from_mode(0o666)).unwrap();
    let o = seat_cmd(&dir, &["enable"], &[PASSWORD]);
    assert_eq!(o.code, 1);
    assert!(o.stderr.contains("not honoured"), "{}", o.stderr);
    let _ = std::fs::remove_dir_all(&dir);
}

/// Not even a first password goes into a folder others may write: the service
/// would not honour it, and whoever could write there could read or swap it.
#[cfg(unix)]
#[test]
fn the_admin_command_writes_nothing_into_a_folder_others_can_write() {
    use std::os::unix::fs::PermissionsExt;
    let Some(dir) = scratch("folder") else {
        return;
    };
    std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777)).unwrap();
    let paths = SeatPaths::for_tests(&dir);
    let o = seat_cmd(&dir, &["set-password"], &[PASSWORD, PASSWORD]);
    assert_eq!(o.code, 1);
    assert!(o.stderr.contains("folder is not one"), "{}", o.stderr);
    assert!(!paths.password().exists() && !paths.file().exists() && !paths.audit().exists());
    let _ = std::fs::remove_dir_all(&dir);
}

/// The built binary (as `cargo test` builds it, with the test feature) works on the
/// system folder alone: a folder named in its environment is not read.
#[test]
fn the_built_command_reads_only_the_system_folder() {
    let Some(dir) = scratch("binary") else {
        return;
    };
    let o = seat_cmd(&dir, &["set-password"], &[PASSWORD, PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    let o = seat_cmd(&dir, &["enable"], &[PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    let run = |args: &[&str]| {
        let out = Command::new(env!("CARGO_BIN_EXE_sds-control"))
            .arg("seat")
            .args(args)
            .env("HERTZFORGE_SEAT_TEST_FOLDER", &dir)
            .output()
            .unwrap();
        (
            out.status.code().unwrap_or(-1),
            String::from_utf8_lossy(&out.stdout).into_owned()
                + &String::from_utf8_lossy(&out.stderr),
        )
    };
    let (code, out) = run(&["--help"]);
    assert_eq!(code, 0, "{out}");
    assert!(out.contains("usage: sds-control seat"), "{out}");
    let (_, out) = run(&["status"]);
    let system = SeatPaths::system().file();
    assert!(
        out.contains(&format!("Setting: {}", system.display())),
        "status names the system folder: {out}"
    );
    assert!(
        !out.contains(&dir.display().to_string()),
        "the folder in the environment is not read: {out}"
    );
    let _ = std::fs::remove_dir_all(&dir);
}

/// The built `sds-control seat`, as an account that is not root and with no
/// system folder made: its arguments are checked before anything else (a mistake
/// exits 2 and says what is wrong); each change is refused at once (exit 1), with
/// no prompt, saying it is root's to make and how to run it; `status` reads; and
/// nothing is made in the system folder. What stays untested here, as it needs
/// root and the system folder: the binary making that folder (mode 0755, or on
/// Windows its owner and list), its prompts at the terminal (rpassword reads the
/// terminal, which a test cannot type into), and its writes. The steps after the
/// prompts are `seat_admin::run`'s, tested above with a typed console.
#[cfg(unix)]
#[test]
fn the_built_command_checks_its_arguments_and_refuses_a_change_without_root() {
    use std::process::Stdio;
    use std::time::{Duration, Instant};
    if nix::unistd::geteuid().is_root() {
        eprintln!("skipped: this test is for an account that is not root");
        return;
    }
    let system = SeatPaths::system();
    let existed = system.dir().exists();
    let run = |args: &[&str]| -> (i32, String) {
        let mut child = Command::new(env!("CARGO_BIN_EXE_sds-control"))
            .arg("seat")
            .args(args)
            .stdin(Stdio::null())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let t0 = Instant::now();
        while child.try_wait().unwrap().is_none() {
            if t0.elapsed() > Duration::from_secs(30) {
                let _ = child.kill();
                panic!("seat {args:?} waited, at a prompt or otherwise");
            }
            std::thread::sleep(Duration::from_millis(20));
        }
        let out = child.wait_with_output().unwrap();
        (
            out.status.code().unwrap_or(-1),
            String::from_utf8_lossy(&out.stdout).into_owned()
                + &String::from_utf8_lossy(&out.stderr),
        )
    };
    for (args, says) in [
        (&["frobnicate"][..], "unknown seat command frobnicate"),
        (
            &["enable", "--listen", "nowhere"][..],
            "is not an address and port",
        ),
        (&["enable", "now"][..], "enable takes [--listen"),
        (&["set-ceiling"][..], "set-ceiling takes one level"),
        (&["set-ceiling", "9"][..], "9"),
        (&["add-client", "bench"][..], "add-client takes"),
        (&["set-password", "extra"][..], "usage: sds-control seat"),
        (&["status", "extra"][..], "usage: sds-control seat"),
    ] {
        let (code, out) = run(args);
        assert_eq!(code, 2, "{args:?}: {out}");
        assert!(out.contains(says), "{args:?} says {says:?}: {out}");
        assert!(
            !out.contains("only root"),
            "{args:?}: the arguments first: {out}"
        );
    }
    let fp = "ab".repeat(32);
    for args in [
        &["set-password"][..],
        &["enable"][..],
        &["enable", "--listen", "127.0.0.1:8794"][..],
        &["disable"][..],
        &["set-ceiling", "2"][..],
        &["add-client", "bench box", &fp, "--ceiling", "1"][..],
        &["remove-client", "bench box"][..],
    ] {
        let (code, out) = run(args);
        assert_eq!(code, 1, "{args:?}: {out}");
        assert!(
            out.contains("which only root may do; nothing was changed")
                && out.contains(&format!("sudo sds-control seat {}", args.join(" "))),
            "{args:?} is refused for root's: {out}"
        );
        assert!(
            !out.to_lowercase().contains("password:"),
            "{args:?} asked for nothing: {out}"
        );
    }
    let (code, out) = run(&["status"]);
    assert_eq!(code, 0, "{out}");
    assert!(
        out.contains(&format!("Setting: {}", system.file().display())),
        "{out}"
    );
    assert_eq!(
        system.dir().exists(),
        existed,
        "nothing was made in the system folder"
    );
}

/// A folder already there that the service would not honour is refused before
/// any change, as it stands: the admin command does not put its owner or list
/// right on its own (others who could write it may have changed what is in it),
/// so even a change that changes nothing is refused rather than "Nothing to
/// change". A folder just made gets the rules.
#[test]
fn the_admin_command_refuses_a_folder_already_there_that_breaks_the_rules() {
    let dir = std::env::temp_dir().join(format!(
        "sds-seat-cli-loose-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    // Others may write it: on Unix mode 0777; on Windows a folder in %TEMP% is
    // the user's own, which the rules refuse as it is.
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o777)).unwrap();
    }
    let paths = SeatPaths::for_tests(&dir);
    let before = seat::check_folder(&paths);
    assert!(before.is_err(), "the test folder breaks the rules");
    let e = seat_admin::prepare_folder(&paths, true).expect_err("refused as it stands");
    assert!(e.contains("not one the service would honour"), "{e}");
    assert_eq!(seat::check_folder(&paths), before, "left as it was");
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(&dir).unwrap().permissions().mode() & 0o777;
        assert_eq!(mode, 0o777, "not put right silently");
    }
    let _ = std::fs::remove_dir_all(&dir);

    // Just made: given the rules (on Windows that needs an elevated process).
    let made = dir.with_extension("made");
    std::fs::create_dir_all(&made).unwrap();
    let paths = SeatPaths::for_tests(&made);
    match seat_admin::prepare_folder(&paths, false) {
        Ok(()) => assert_eq!(seat::check_folder(&paths), Ok(())),
        Err(e) if cfg!(windows) => eprintln!("skipped the made folder: {e}"),
        Err(e) => panic!("{e}"),
    }
    let _ = std::fs::remove_dir_all(&made);
}
