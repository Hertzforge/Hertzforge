//! The parity vectors in `tests/data/mimo_twr_parity.json` still hold: every
//! case's outputs, recomputed, agree with the file to rounding. A change to
//! a law that moves a number fails here; the file is rewritten by the
//! example `mimo_twr_parity_vectors` only when the change is meant.

mod common;

use common::parity::{compare, file_json};

/// Rounding only: the shared SVD's last bits can differ between platforms.
const ROUNDING: f64 = 1e-9;

#[test]
fn mimo_twr_parity_vectors_hold() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/mimo_twr_parity.json"
    );
    let stored: serde_json::Value =
        serde_json::from_str(&std::fs::read_to_string(path).expect("the parity vectors"))
            .expect("json");
    compare(&stored, &file_json(), ROUNDING, "file").unwrap();
}

#[test]
fn mimo_twr_parity_vectors_cover_the_sizes_and_the_refusal() {
    let fresh = file_json();
    let cases = fresh["cases"].as_array().unwrap();
    let sizes: Vec<(u64, u64, bool)> = cases
        .iter()
        .map(|c| {
            (
                c["controls"].as_u64().unwrap(),
                c["drives"].as_u64().unwrap(),
                !c["segment_len"].is_null(),
            )
        })
        .collect();
    assert_eq!(
        sizes,
        vec![(2, 2, false), (6, 3, false), (3, 6, false), (2, 2, true)]
    );
    assert_eq!(cases[2]["outputs"]["paired"]["refused"], "wide_setup");
}
