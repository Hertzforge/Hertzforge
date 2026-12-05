//! The choice of a MIMO TWR law: the built-in laws by name and law files of
//! the `twr-mimo` world by catalog id or path.
//!
//! - [`choice`]: an id to the factory a run builds its law with
//!   ([`resolve`]), a law file by path ([`load_law_file`]).
//! - [`native`]: the built-in laws as the core's law ([`BuiltinFactory`]),
//!   built by the SDK's one constructor, the same code a law file runs.
//! - [`wasm`]: a law file as the core's law ([`WasmTwrMimoLawFactory`]).
//! - [`segment`]: one seed or iterate of the whole record, called once per
//!   segment when the setup splits it and joined by the law math's
//!   cross-fade ([`call_whole`]); a fault in any segment is a miss for the
//!   whole call.
//! - [`facts`]: the catalog entries and what the law picker shows, and the
//!   simulator-only list.
//! - [`check`]: the law check's cases, their requirements and the judge of
//!   a run; the runner is handed in.
//!
//! Built-in ids are resolved here, per world: `matrix` and `paired` are also
//! the names of laws of other worlds, and the single-output catalog's lookup
//! never answers for this world.

pub mod check;
pub mod choice;
pub mod facts;
pub mod native;
pub mod probe;
pub mod segment;
pub mod wasm;

use hertzforge_mimo_twr::{BUILTIN_LAW_IDS, DEFAULT_LAW_ID};
use hertzforge_random_laws::LawWorld;

pub use choice::{load_law_file, resolve, resolve_builtin, resolve_builtin_with, ResolveError};
pub use facts::{all_facts, KnownFailure, LawFacts, TwrMimoEntry, SIMULATOR_ONLY};
pub use hertzforge_random_laws::TWR_MIMO_CHECK_VERSION;
pub use native::BuiltinFactory;
pub use probe::{UnseenProbe, UnseenProbeFactory};
pub use segment::{call_whole, SegmentMiss, WholeAnswer};
pub use wasm::{WasmTwrMimoLaw, WasmTwrMimoLawFactory};

/// The catalog world of a MIMO TWR law.
pub const WORLD: LawWorld = LawWorld::TwrMimo;

/// Whether `id` names a built-in MIMO TWR law.
pub fn is_builtin(id: &str) -> bool {
    BUILTIN_LAW_IDS.contains(&id)
}

/// The built-in law `id` names in this world, or `None` when it names none
/// (a law file's id, or a law of another world): its id as built in.
pub fn builtin_id(id: &str) -> Option<&'static str> {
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
        for id in ["matrix", "gradient", "paired", "followed", "tempered"] {
            assert!(is_builtin(id), "{id}");
            assert_eq!(builtin_id(id), Some(id));
        }
        // The single-output TWR law and other worlds' laws are not built in
        // here.
        for id in ["twr_correct", "inverse", "steepest_descent", ""] {
            assert!(!is_builtin(id), "{id}");
            assert_eq!(builtin_id(id), None);
        }
        assert_eq!(default_law(), "matrix");
        assert_eq!(TWR_MIMO_CHECK_VERSION, "mimo-twr-check 8");
    }
}
