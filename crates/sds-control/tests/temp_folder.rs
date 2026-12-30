//! What becomes of a test's own folder: gone when the test passed, kept when it failed.

#[path = "support/temp_folder.rs"]
mod temp_folder;

use std::path::PathBuf;
use std::sync::mpsc::channel;
use temp_folder::removed_after;

fn named(name: &str) -> PathBuf {
    std::env::temp_dir().join(format!("sds-temp-folder-{name}-{}", std::process::id()))
}

/// The folder asked for and made with a file in it, as a test does.
fn made(name: &str) -> PathBuf {
    let folder = removed_after(named(name));
    std::fs::create_dir_all(&folder).unwrap();
    std::fs::write(folder.join("run.json"), "{}").unwrap();
    folder
}

/// `test` on a thread of its own that catches its panic, as the test harness runs one.
fn run(test: impl FnOnce() + Send + 'static) {
    std::thread::spawn(|| {
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(test));
    })
    .join()
    .unwrap();
}

#[test]
fn a_passed_tests_folder_goes_and_a_failed_ones_stays() {
    if std::env::var_os("HERTZFORGE_KEEP_TEST_FOLDERS").is_some() {
        return;
    }
    run(|| {
        made("passed");
    });
    assert!(!named("passed").exists());

    run(|| {
        made("failed");
        panic!("a test that fails");
    });
    assert!(named("failed").join("run.json").is_file());
    std::fs::remove_dir_all(named("failed")).unwrap();

    run(|| {
        temp_folder::panic_expected();
        made("expected");
        panic!("a test that passes by its panic");
    });
    assert!(!named("expected").exists());
}

#[test]
fn a_folder_two_tests_share_goes_with_the_last_of_them() {
    if std::env::var_os("HERTZFORGE_KEEP_TEST_FOLDERS").is_some() {
        return;
    }
    let (ready, is_ready) = channel();
    let (end, may_end) = channel::<()>();
    let other = std::thread::spawn(move || {
        made("shared");
        ready.send(()).unwrap();
        may_end.recv().unwrap();
    });
    is_ready.recv().unwrap();
    run(|| {
        made("shared");
    });
    assert!(named("shared").exists());
    end.send(()).unwrap();
    other.join().unwrap();
    assert!(!named("shared").exists());
}
