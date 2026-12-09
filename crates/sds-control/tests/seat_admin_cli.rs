//! `sds-control seat ...`, the station-side admin command (docs/agent-seat.md), run
//! as the built binary on a folder of the test's own (the `seat-test-folder`
//! feature, which gives the passwords on standard input in place of the terminal).
//! Nothing changes without the admin password; the first `set-password` makes it;
//! every change is written whole and audited in one line; `status` never shows the
//! password hash.

use sds_control::seat_setting::{self as seat, SeatPaths, SeatSummary};
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

const PASSWORD: &str = "a long admin password";

struct Out {
    code: i32,
    stdout: String,
    stderr: String,
}

fn seat_cmd(dir: &Path, args: &[&str], passwords: &[&str]) -> Out {
    let mut child = Command::new(env!("CARGO_BIN_EXE_sds-control"))
        .arg("seat")
        .args(args)
        .env("HERTZFORGE_SEAT_TEST_FOLDER", dir)
        .env_remove("SUDO_USER")
        .env_remove("SUDO_UID")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    {
        let mut stdin = child.stdin.take().unwrap();
        for p in passwords {
            writeln!(stdin, "{p}").unwrap();
        }
    }
    let out = child.wait_with_output().unwrap();
    Out {
        code: out.status.code().unwrap_or(-1),
        stdout: String::from_utf8_lossy(&out.stdout).into_owned(),
        stderr: String::from_utf8_lossy(&out.stderr).into_owned(),
    }
}

/// A folder of the test's own: `tag` keeps two tests apart, as the clock alone may
/// not (macOS reads it to the microsecond).
fn scratch(tag: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "sds-seat-cli-{tag}-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(&dir, std::fs::Permissions::from_mode(0o755)).unwrap();
    }
    dir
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
    let dir = scratch("password");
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
    assert!(seat::verify_password(
        s.admin_password.as_deref().unwrap(),
        PASSWORD
    ));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let mode = std::fs::metadata(paths.file())
            .unwrap()
            .permissions()
            .mode();
        assert_eq!(mode & 0o777, 0o644);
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
        assert!(!f[1].is_empty(), "{l}");
        assert!(!l.contains("argon2"), "{l}");
    }
    let _ = std::fs::remove_dir_all(&dir);
}

#[cfg(unix)]
#[test]
fn the_admin_command_will_not_change_a_setting_it_would_not_honour() {
    use std::os::unix::fs::PermissionsExt;
    let dir = scratch("honour");
    let paths = SeatPaths::for_tests(&dir);
    let o = seat_cmd(&dir, &["set-password"], &[PASSWORD, PASSWORD]);
    assert_eq!(o.code, 0, "{}", o.stderr);
    std::fs::set_permissions(paths.file(), std::fs::Permissions::from_mode(0o666)).unwrap();
    let o = seat_cmd(&dir, &["enable"], &[PASSWORD]);
    assert_eq!(o.code, 1);
    assert!(o.stderr.contains("not honoured"), "{}", o.stderr);
    let _ = std::fs::remove_dir_all(&dir);
}
