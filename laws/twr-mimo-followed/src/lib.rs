//! The built-in MIMO TWR law `followed` as a law file: matrix's correction through a model that moves toward what the plays measured.
//!
//! It is the controller's own law, built by the same constructor
//! ([`builtin::config`]): this crate only carries it across the law interface,
//! with the manifest from the same declaration ([`builtin::FOLLOWED`]) as the
//! controller's catalog entry. Its model lives in the instance between calls,
//! so under a segmented call it moves once per play, after the last segment.

use hertzforge_law_sdk::twr_mimo::builtin::{self, BuiltinFile};
use hertzforge_law_sdk::twr_mimo::*;
use hertzforge_law_sdk::{export_twr_mimo_law, Params};

/// `followed` behind the law interface.
pub struct FollowedFile(BuiltinFile);

impl TwrMimoLaw for FollowedFile {
    fn describe() -> MimoTwrManifest {
        builtin::FOLLOWED.manifest()
    }

    fn new(setup: Setup, params: Params) -> Result<Self, String> {
        BuiltinFile::new(&builtin::FOLLOWED, &setup, &params).map(FollowedFile)
    }

    fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.0.seed(inputs)
    }

    fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.0.iterate(inputs)
    }
}

export_twr_mimo_law!(FollowedFile);
