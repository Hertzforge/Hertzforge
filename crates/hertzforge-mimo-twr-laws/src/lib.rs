//! The choice of a MIMO TWR law: the built-in laws by name and law files of
//! the `twr-mimo` world by catalog id.
//!
//! Built-in ids are resolved here, per world: `matrix` and `paired` are also
//! the names of laws of other worlds, and the single-output catalog's lookup
//! never answers for this world. This version holds the names only: which ids
//! are built in, the world a law file must be of, and the version of the law
//! check a law file must have passed to arm on hardware. Resolving an id to
//! the factory a run builds its law with, the facts the law picker shows, the
//! law check and the parity runs are not in this version.

use hertzforge_mimo_twr::{BUILTIN_LAW_IDS, DEFAULT_LAW_ID};
use hertzforge_random_laws::LawWorld;

pub use hertzforge_random_laws::TWR_MIMO_CHECK_VERSION;

/// The catalog world of a MIMO TWR law.
pub const WORLD: LawWorld = LawWorld::TwrMimo;

/// Whether `id` names a built-in MIMO TWR law.
pub fn is_builtin(id: &str) -> bool {
    BUILTIN_LAW_IDS.contains(&id)
}

/// The built-in law `id` names in this world, or `None` when it names none
/// (a law file's id, or a law of another world): its id as built in.
pub fn resolve_builtin(id: &str) -> Option<&'static str> {
    BUILTIN_LAW_IDS.iter().copied().find(|b| *b == id)
}

/// The law a run uses when it names none.
pub fn default_law() -> &'static str {
    DEFAULT_LAW_ID
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_the_built_in_laws_are_named_and_the_world_is_twr_mimo() {
        assert_eq!(WORLD.as_str(), "twr_mimo");
        assert_eq!(WORLD.test_type(), "MIMO TWR");
        for id in ["matrix", "gradient", "paired"] {
            assert!(is_builtin(id), "{id}");
            assert_eq!(resolve_builtin(id), Some(id));
        }
        // The single-output TWR law and other worlds' laws are not built in
        // here.
        for id in ["twr_correct", "inverse", "steepest_descent", ""] {
            assert!(!is_builtin(id), "{id}");
            assert_eq!(resolve_builtin(id), None);
        }
        assert_eq!(default_law(), "matrix");
        assert_eq!(TWR_MIMO_CHECK_VERSION, "mimo-twr-check 1");
    }
}
