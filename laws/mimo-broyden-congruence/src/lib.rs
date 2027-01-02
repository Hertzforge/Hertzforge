//! A built-in multiple-output Random law, the Broyden congruence law (method by N. Hunter), as a
//! law file. It is the controller's own [`BroydenCongruenceLaw`]: this crate exports it across the
//! law interface and adds nothing, and its manifest comes from the same declaration as the
//! controller's catalog entry.

use hertzforge_law_sdk::export_mimo_law;
use hertzforge_mimo_laws::law_file::LawFile;
use hertzforge_mimo_laws::{BroydenCongruenceLaw, WithFrfUpdate};

export_mimo_law!(LawFile<WithFrfUpdate<BroydenCongruenceLaw>>, loop_spectra);
