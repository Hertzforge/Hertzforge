//! The mathematics of the multiple-drive time waveform replication control
//! laws: recorded time histories reproduced at several control points from
//! several drives, corrected between plays, with nothing around it.
//!
//! The controller plays the whole record on every drive, measures every
//! control, refers both to full level, and between plays a law builds the
//! next drive for the whole record. The laws here work on plain records
//! (flat, one channel after another) and on the identification's model, a
//! stack of complex `controls x drives` matrices on the identification grid.
//!
//! - [`model`]: the model on its grid, its interpolation to any record line
//!   (magnitude and unwrapped phase), the trust mask per control.
//! - [`inverse`]: the per-line inverse by shape through the singular values
//!   (the inverse for a square line, least squares for more controls than
//!   drives, least norm for more drives), with truncation or Tikhonov and a
//!   condition limit, and control weights.
//! - [`matrix`]: `D+ = D + g Z (R - Y)` on trusted lines in the band, with the
//!   growth clamp per line and on the peak. The default law.
//! - [`followed`]: `matrix` whose model follows the plays: after each play
//!   the model moves toward what the play measured (one play's spectral
//!   estimate, or two plays' secant), then `matrix`'s step.
//! - [`tempered`]: `matrix` whose gain is tempered line by line by the
//!   identification's coherence and by whether the line's error grew, with a
//!   step back to the best drive where a band's error grew.
//! - [`gradient`]: `D+ = D + g a H^H (R - Y)`, `a = 1 / s_max^2` per line. No
//!   inverse is formed.
//! - [`paired`]: each drive corrected from its paired control through that
//!   pair's own response. Square and tall setups with a stated pairing.
//! - [`predict`]: the prediction before the first play: the first drive, the
//!   reachable reference and the unreachable part per control, the predicted
//!   peak and rms per drive, the condition number by line.
//! - [`segment`]: the split of a record into half-overlapped power-of-two
//!   segments under a window that sums to one, and the join.
//! - [`clamp`], [`spectrum`], [`refusal`]: the growth clamps, the transforms
//!   and the refusals by name.
//!
//! **No matrix is held per record line.** A record line's matrix is formed
//! from the model, used and dropped; what a law holds per record line is one
//! spectrum per channel.
//!
//! No module uses a clock, thread, file or random number, so a law file built
//! for WebAssembly and the controller's native laws run the same code.
//!
//! # Conventions
//!
//! - Records are flat: channel `c`, sample `k` at `data[c * record_len + k]`.
//!   `record_len` is a power of two (the padded grid).
//! - Everything a law sees is at full level: the reference, the response and
//!   the drive in force are referred to full level by the controller, and a
//!   law returns the full-level drive. Nothing here scales for level.
//! - Spectra are the one-sided transform under the negative exponent,
//!   `X[k] = sum_n x[n] exp(-j 2 pi k n / N)`, `N / 2 + 1` lines at
//!   `fs / N`. A delay `tau` is the factor `exp(-j 2 pi f tau)`.
//! - The model `H` maps drive spectra to control spectra, `Y = H D` per line.
//!   Matrices are row-major, controls by drives (an inverse is drives by
//!   controls).
//! - The rate is stated on every call that needs it, never assumed.
//! - rms readings are about the mean.

#![forbid(unsafe_code)]
#![warn(missing_docs)]

pub mod clamp;
pub mod followed;
pub mod gradient;
pub mod inverse;
pub mod law;
pub mod matrix;
pub mod model;
pub mod paired;
pub mod predict;
pub mod refusal;
pub mod segment;
pub mod spectrum;
pub mod tempered;

pub use hertzforge_sdm::C64;
pub use law::{Context, RecordLaw, Shape, Step};
pub use model::Model;
pub use refusal::Refusal;
