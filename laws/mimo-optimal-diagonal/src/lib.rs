//! A built-in multiple-output Random law, N. Hunter's optimal diagonal method with its handoff to
//! the Broyden congruence law, as a law file. It is the controller's own [`OptimalDiagonalLaw`]:
//! this crate only exports it across the law interface, with the manifest built from the same
//! declaration as the controller's catalog entry. A law file has no clock, so the law's own time
//! limit does not act here; the host's deadline does.

use hertzforge_law_sdk::export_mimo_law;
use hertzforge_mimo_laws::law_file::LawFile;
use hertzforge_mimo_laws::{OptimalDiagonalLaw, WithFrfUpdate};

export_mimo_law!(LawFile<WithFrfUpdate<OptimalDiagonalLaw>>, loop_spectra);
