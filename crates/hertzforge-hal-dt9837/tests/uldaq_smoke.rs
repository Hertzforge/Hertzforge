//! The real uldaq library, with no module attached. Ignored by default: it
//! needs `HERTZFORGE_ULDAQ_PATH` (or the library on the default search path).
//!
//! ```text
//! HERTZFORGE_ULDAQ_PATH=/path/to/libuldaq.1.dylib \
//!     cargo test -p hertzforge-hal-dt9837 --test uldaq_smoke -- --ignored --nocapture
//! ```

use hertzforge_hal::{AcquisitionConfig, Backend};
use hertzforge_hal_dt9837::{enumerate, DriverChoice, Dt9837Backend, DtConfig};

#[test]
#[ignore = "needs the uldaq library; run with --ignored"]
fn the_library_loads_sees_nothing_and_open_refuses() {
    let devices = enumerate(DriverChoice::Native).expect("the uldaq library did not load");
    println!("inventory: {} module(s)", devices.len());
    assert!(
        devices.is_empty(),
        "this check is for a bench with no module: {devices:?}"
    );

    let cfg = DtConfig::from_physical(&["DT9837A-0/ai0".to_string()], &[]).unwrap();
    let mut b = Dt9837Backend::new(
        DriverChoice::Native,
        cfg,
        AcquisitionConfig::new(51_200.0, 1024),
    );
    let err = b
        .open()
        .expect_err("open must refuse with no module attached");
    println!("open: {err}");
    assert!(err.to_string().contains("no DT9837A found"), "{err}");
}

/// The control service opens the card on one thread and closes it on another, long after
/// the first has ended. On macOS the library ties itself to the thread that first scans,
/// and unloading it once that thread was gone ended the whole process. So the first scan
/// is made on a thread that stays, and the library is never unloaded.
#[test]
#[cfg(unix)]
#[ignore = "needs the uldaq library; run with --ignored"]
fn the_library_stays_loaded_after_its_last_user() {
    use libloading::os::unix::Library;
    const RTLD_LAZY: i32 = 0x1;
    const RTLD_NOLOAD: i32 = if cfg!(target_os = "macos") { 0x10 } else { 0x4 };

    let path =
        std::env::var("HERTZFORGE_ULDAQ_PATH").expect("HERTZFORGE_ULDAQ_PATH names the library");
    std::thread::spawn(|| enumerate(DriverChoice::Native).map(|d| d.len()))
        .join()
        .expect("the scan's thread ended badly")
        .expect("the uldaq library did not load");
    // SAFETY: with RTLD_NOLOAD this only asks whether the library is in the process.
    let there = unsafe { Library::open(Some(&path), RTLD_LAZY | RTLD_NOLOAD) };
    assert!(there.is_ok(), "the library was unloaded with its last user");
}

/// The same with a card: opened and read on one thread, closed on another.
#[test]
#[ignore = "needs a DT9837A; run with --ignored"]
fn a_card_opened_on_a_thread_that_ended_closes_on_another() {
    let devices = enumerate(DriverChoice::Native).expect("the uldaq library did not load");
    let dev = devices.first().expect("no module").clone();
    for _ in 0..3 {
        let input = dev.inputs[0].id.clone();
        let mut b = std::thread::spawn(move || {
            let cfg = DtConfig::from_physical(&[input], &[]).unwrap();
            let mut b = Dt9837Backend::new(
                DriverChoice::Native,
                cfg,
                AcquisitionConfig::new(12_800.0, 1024),
            );
            b.open().expect("open");
            b.arm().expect("arm");
            b.start().expect("start");
            b
        })
        .join()
        .expect("the opening thread ended badly");
        std::thread::spawn(move || {
            b.stop().expect("stop");
            b.close().expect("close");
        })
        .join()
        .expect("the closing thread ended badly");
    }
}
