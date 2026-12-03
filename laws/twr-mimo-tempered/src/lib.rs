//! The built-in MIMO TWR law `tempered` as a law file: matrix's correction with its gain tempered line by line and a step back where a band's error grew.
//!
//! It is the controller's own law, built by the same constructor
//! ([`builtin::config`]): this crate only carries it across the law interface,
//! with the manifest from the same declaration ([`builtin::TEMPERED`]) as the
//! controller's catalog entry. Its rule lives in the instance between calls;
//! under a segmented call each segment keeps its own.

use hertzforge_law_sdk::twr_mimo::builtin::{self, BuiltinFile};
use hertzforge_law_sdk::twr_mimo::*;
use hertzforge_law_sdk::{export_twr_mimo_law, Params};

/// `tempered` behind the law interface.
pub struct TemperedFile(BuiltinFile);

impl TwrMimoLaw for TemperedFile {
    fn describe() -> MimoTwrManifest {
        builtin::TEMPERED.manifest()
    }

    fn new(setup: Setup, params: Params) -> Result<Self, String> {
        BuiltinFile::new(&builtin::TEMPERED, &setup, &params).map(TemperedFile)
    }

    fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.0.seed(inputs)
    }

    fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.0.iterate(inputs)
    }
}

export_twr_mimo_law!(TemperedFile);
