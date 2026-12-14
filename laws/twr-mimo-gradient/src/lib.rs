//! The built-in MIMO TWR law `gradient` as a law file: the correction along the identification's adjoint, with no inverse formed.
//!
//! It is the controller's own law, built by the same constructor
//! ([`builtin::config`]): this crate only carries it across the law interface,
//! with the manifest from the same declaration ([`builtin::GRADIENT`]) as the
//! controller's catalog entry.

use hertzforge_law_sdk::twr_mimo::builtin::{self, BuiltinFile};
use hertzforge_law_sdk::twr_mimo::*;
use hertzforge_law_sdk::{export_twr_mimo_law, Params};

/// `gradient` behind the law interface.
pub struct GradientFile(BuiltinFile);

impl TwrMimoLaw for GradientFile {
    fn describe() -> MimoTwrManifest {
        builtin::GRADIENT.manifest()
    }

    fn new(setup: Setup, params: Params) -> Result<Self, String> {
        BuiltinFile::new(&builtin::GRADIENT, &setup, &params).map(GradientFile)
    }

    fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.0.seed(inputs)
    }

    fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.0.iterate(inputs)
    }
}

export_twr_mimo_law!(GradientFile);
