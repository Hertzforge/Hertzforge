//! Write the control part of the protocol description file, `schema/interface.json`,
//! from the seat's method table and `schema/protocol.schema.json`
//! (`sds_control::interface`). The `analysis` part already in the file is kept;
//! `schema/make_interface.py` writes it.
//!
//! ```text
//! cargo run -p sds-control --example interface
//! ```

use sds_control::interface;
use serde_json::Value;

fn main() {
    let schema: Value = serde_json::from_str(
        &std::fs::read_to_string(interface::schema_path()).expect("the protocol schema exists"),
    )
    .expect("the protocol schema is JSON");
    let path = interface::path();
    let existing: Option<Value> = std::fs::read_to_string(&path)
        .ok()
        .map(|t| serde_json::from_str(&t).expect("schema/interface.json is JSON"));
    let text = interface::text(&interface::file(&schema, existing.as_ref()));
    std::fs::write(&path, text).expect("schema/interface.json is writable");
    println!("wrote {}", path.display());
}
