//! Writes the parity vectors to `tests/data/mimo_twr_parity.json`:
//!
//! ```text
//! cargo run -p hertzforge-mimo-twr-law-math --example mimo_twr_parity_vectors
//! ```
//!
//! The cases and their outputs are defined in `tests/common/parity.rs`, which
//! the test `mimo_twr_parity_vectors_hold` uses to check the file.

#[path = "../tests/common/mod.rs"]
mod common;

fn main() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/mimo_twr_parity.json"
    );
    let mut text = serde_json::to_string(&common::parity::file_json()).expect("json");
    text.push('\n');
    std::fs::write(path, &text).expect("write the parity vectors");
    println!("wrote {} bytes to {path}", text.len());
}
