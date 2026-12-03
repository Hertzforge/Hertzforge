//! The MIMO TWR laws in a catalog: the facts the picker shows, built-ins
//! first and then an imported law file, and a choice resolved by its id. A
//! law file of another world is refused by name, not taken for unknown.

mod common;

use common::*;
use hertzforge_mimo_twr_laws::{all_facts, resolve, ResolveError, SIMULATOR_ONLY};
use hertzforge_random_laws::{CheckStatus, LawCatalog};
use std::path::PathBuf;
use std::time::Duration;

/// A fresh data folder for one test, removed when dropped.
struct Scratch(PathBuf);

impl Scratch {
    fn new(name: &str) -> Self {
        let p = std::env::temp_dir().join(format!("mimo_twr_{name}_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&p);
        std::fs::create_dir_all(&p).unwrap();
        Self(p)
    }
}

impl Drop for Scratch {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

#[test]
fn mimo_twr_the_catalog_shows_the_builtins_then_an_imported_law_file_and_resolves_both() {
    let dir = Scratch::new("catalog");
    let mut catalog = LawCatalog::open(&dir.0).unwrap();
    let facts = all_facts(&catalog);
    let ids: Vec<&str> = facts.iter().map(|f| f.id.as_str()).collect();
    assert_eq!(
        ids,
        ["matrix", "gradient", "paired", "followed", "tempered"]
    );
    // `gradient`, `paired`, `followed` and `tempered` run on the simulator
    // only.
    assert_eq!(
        SIMULATOR_ONLY,
        ["gradient", "paired", "followed", "tempered"]
    );
    for f in &facts {
        assert!(f.builtin, "{}", f.id);
        assert_eq!(f.simulator_only, f.id != "matrix", "{}", f.id);
        assert!(f.limits.is_some(), "{} states its limit", f.id);
        assert_eq!(f.check, CheckStatus::BuiltIn);
        // No built-in states a scored case it fails: `matrix`, which arms on
        // hardware, passes every one at the check in force, and the
        // simulator-only laws state none.
        assert!(f.known_failures.is_empty(), "{}", f.id);
    }
    assert_eq!(facts[2].shapes.len(), 2, "paired refuses the wide shape");

    let e = catalog
        .import(&law_path(file_of("gradient")))
        .expect("the law file imports");
    let facts = all_facts(&catalog);
    assert_eq!(facts.len(), 6);
    let file = &facts[5];
    assert_eq!(file.id, e.id);
    assert!(!file.builtin && file.limits.is_none() && !file.simulator_only);
    assert!(file.known_failures.is_empty());
    assert_eq!(file.check, CheckStatus::Unchecked);
    assert_eq!(file.shapes, facts[1].shapes);
    assert_eq!(file.values, facts[1].values);

    let s = setup(3, 3, 1 << 12, None);
    for id in ["matrix", e.id.as_str()] {
        let f = resolve(&catalog, id, Vec::new(), Duration::from_secs(30)).unwrap();
        assert!(f.build(&s).is_ok(), "{id} builds");
    }
    assert!(matches!(
        resolve(&catalog, "nothing", Vec::new(), Duration::from_secs(1)),
        Err(ResolveError::Unknown(_))
    ));
}

#[test]
fn mimo_twr_a_law_file_of_another_world_is_refused_by_its_world() {
    let dir = Scratch::new("world");
    let mut catalog = LawCatalog::open(&dir.0).unwrap();
    let e = catalog
        .import(&law_path("hertzforge_law_twr_correct"))
        .expect("the law file imports");
    let got = resolve(&catalog, &e.id, Vec::new(), Duration::from_secs(1));
    assert!(
        matches!(got, Err(ResolveError::WrongWorld { .. })),
        "{:?}",
        got.err()
    );
    assert!(all_facts(&catalog).iter().all(|f| f.id != e.id));
    // A built-in id of another world is not a MIMO TWR law either.
    assert!(matches!(
        resolve(&catalog, "hinv", Vec::new(), Duration::from_secs(1)),
        Err(ResolveError::WrongWorld { .. })
    ));
}
