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
