//! The law host's `twr-mimo` world: this version of the host recognizes a MIMO
//! TWR law file by its world and refuses to load it, by name, and refuses a law
//! file of another world as not a MIMO TWR law.

use hertzforge_law_host::{HostConfig, LawError, LawHost, TWR_MIMO_WORLD};
use std::path::PathBuf;

fn law_bytes(name: &str) -> Vec<u8> {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().expect("the test binary knows its own path");
    for dir in exe.ancestors().skip(1) {
        let p: PathBuf = dir.join("wasm32-wasip2").join("release").join(&file);
        if p.is_file() {
            return std::fs::read(&p).unwrap();
        }
    }
    panic!("the law file {file} is not built. Run `bash scripts/build_laws.sh`.");
}

const MINIMAL: &str = "law_fixture_twr_mimo_minimal";
const SHOCK_MIMO: &str = "law_fixture_shock_mimo_minimal";

fn host() -> LawHost {
    LawHost::new(HostConfig::default()).unwrap()
}

fn not_a_law(e: LawError) -> String {
    match e {
        LawError::NotALaw(why) => why,
        other => panic!("expected NotALaw, got {other:?}"),
    }
}

#[test]
fn mimo_twr_the_world_is_named() {
    assert_eq!(TWR_MIMO_WORLD, "twr-mimo");
}

#[test]
fn mimo_twr_a_law_file_is_recognized_and_refused_by_name() {
    let h = host();
    let why = not_a_law(h.load_twr_mimo(&law_bytes(MINIMAL)).unwrap_err());
    assert!(why.contains("MIMO TWR law"), "{why}");
    assert!(why.contains("twr-mimo"), "{why}");
    assert!(why.contains("cannot load yet"), "{why}");
}

#[test]
fn mimo_twr_load_any_recognizes_the_world_and_refuses_it_by_name() {
    let h = host();
    let why = match h.load_any(&law_bytes(MINIMAL)) {
        Err(e) => not_a_law(e),
        Ok(l) => panic!("a MIMO TWR law file loaded as {}", l.world()),
    };
    assert!(why.contains("cannot load yet"), "{why}");
    assert!(!why.contains("not a single-output law"), "{why}");
}

#[test]
fn mimo_twr_a_law_file_of_another_world_is_not_a_mimo_twr_law() {
    let h = host();
    let why = not_a_law(h.load_twr_mimo(&law_bytes(SHOCK_MIMO)).unwrap_err());
    assert!(why.starts_with("not a MIMO TWR law"), "{why}");
    // The other loaders are unchanged: the MIMO Shock file still loads as one.
    assert_eq!(
        h.load_any(&law_bytes(SHOCK_MIMO)).unwrap().world(),
        "shock-mimo"
    );
}

#[test]
fn mimo_twr_bytes_that_are_not_a_component_fail_to_compile() {
    assert!(matches!(
        host().load_twr_mimo(b"not wasm"),
        Err(LawError::Compile(_))
    ));
}
