//! The waveform replication structures: cross-coupled plates for multiple-drive time
//! waveform replication, at [`TWR_RATE_HZ`] over [`TWR_BAND_HZ`], each with a full level
//! stated as a random reference, a delay on every path, measurement noise at a stated
//! level with its own seed, and (on the level-dependent ones) a level rule per mode.
//!
//! | Name | Outputs x drives | What it is for |
//! |---|---|---|
//! | `twr-linear-4x4` | 4 x 4 | the linear case: lightly damped, strongly cross-coupled, one long-delayed cross path |
//! | `twr-softening-4x4-mild` | 4 x 4 | the plate softening: every resonance down a quarter of a half-power bandwidth at its reference amplitude, damping x 1.2 |
//! | `twr-softening-4x4-moderate` | 4 x 4 | the plate softening: every resonance down one half-power bandwidth at its reference amplitude, damping x 1.75 |
//! | `twr-tall-6x3` | 6 x 3 | more controls than drives |
//! | `twr-wide-3x6` | 3 x 6 | more drives than controls |
//! | `twr-base-article-5x4` | 4 base controls and 1 article limit response x 4 | a limit channel on an article that reads several times the base at its resonance |
//! | `twr-near-singular-4x4` | 4 x 4 | drives 3 and 4 nearly the same at the controls over [`TWR_NEAR_SINGULAR_BAND_HZ`] |
//! | `twr-linear-24x12` | 24 x 12 | the module's largest size, on the same recipe, for long records |
//!
//! # The model
//!
//! Every structure is a [`PlantModel::Jointed`] model: acceleration-shaped modes on a
//! mass line (outputs in g, drives in volts), the equalized step fitted to the top of the
//! band (so the small-signal response is the continuous model's within about 0.1 dB,
//! [`JointedPlant::step_delay_samples`] samples late on every path), a delay per output
//! that is not a whole number of samples on every output but the first, and on the
//! 4 x 4 plate, the tall, the wide and the large structures one [`DelayedPath`]: a gain
//! from one drive to one control a few milliseconds late. So the delay of path `(i, j)`
//! is the step's two samples, plus control `i`'s delay, plus the delayed path's own
//! where there is one ([`TwrStructure::path_delay_s`]).
//!
//! # Full level and calibration
//!
//! Each structure states a full level, [`TwrStructure::full_level_g_rms`]: every control
//! playing band-limited random over [`TWR_BAND_HZ`] with a flat spectrum at that rms,
//! independent from control to control. The drives that make the small-signal structure
//! play it are the pseudo-inverse of the controlled rows line by line (the inverse when
//! square, least squares when tall, the least drive when wide). Each mode's reference
//! amplitude, the modal displacement at which its level rule reaches its stated drop and
//! damping, is [`TWR_ENVELOPE_SIGMAS`] times the rms modal displacement those drives give
//! it: in a full-level play a mode's amplitude envelope (Rayleigh for a narrow-band
//! response) is above its reference about `exp(-2)`, 13.5 percent, of the time, and its
//! rms envelope sits at about 0.71 of it. The rms is the integral over the band of the
//! drives' spectrum through the mode, on a log grid of [`TWR_CALIBRATION_LINES`] lines.
//!
//! # Noise
//!
//! [`TwrStructure::noise_level`] is the measurement noise on every response, g rms:
//! [`TWR_NOISE_FRACTION`] of the full level (60 dB under it). [`TwrStructure::noise_seed`]
//! is the seed a station draws it with. The station applies both; the model itself is
//! noise-free.

use super::{plate_shape, Conditioning, Geometry, NamedPlant, Placement};
use crate::jointed::{DelayedPath, JointedMode, JointedPlant, JointedStep, LevelRule};
use crate::plant::PlantModel;
use crate::Xorshift64;
use hertzforge_sdm::{linalg, MatrixStack, C64};
use std::f64::consts::{PI, TAU};

/// The rate every waveform replication structure is stated at, Hz.
pub const TWR_RATE_HZ: f64 = 8192.0;

/// The band the structures are calibrated over, Hz.
pub const TWR_BAND_HZ: (f64, f64) = (10.0, 2000.0);

/// A mode's reference amplitude over its rms modal displacement at full level.
pub const TWR_ENVELOPE_SIGMAS: f64 = 2.0;

/// The measurement noise over the full level (60 dB under it).
pub const TWR_NOISE_FRACTION: f64 = 1e-3;

/// The band, Hz, over which `twr-near-singular-4x4`'s drives 3 and 4 are nearly the same
/// at the controls: their columns differ by under 0.3 of their size and the smallest
/// singular value is more than 30 dB under the largest across it (the tests recompute
/// both).
pub const TWR_NEAR_SINGULAR_BAND_HZ: (f64, f64) = (395.0, 445.0);

/// The lines of the calibration's log grid over [`TWR_BAND_HZ`].
pub const TWR_CALIBRATION_LINES: usize = 4000;

/// The standard waveform replication structures, by name (see the module docs).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum TwrStructure {
    /// `twr-linear-4x4`.
    Linear4x4,
    /// `twr-softening-4x4-mild`.
    SofteningMild4x4,
    /// `twr-softening-4x4-moderate`.
    SofteningModerate4x4,
    /// `twr-tall-6x3`.
    Tall6x3,
    /// `twr-wide-3x6`.
    Wide3x6,
    /// `twr-base-article-5x4`.
    BaseArticle5x4,
    /// `twr-near-singular-4x4`.
    NearSingular4x4,
    /// `twr-linear-24x12`.
    Linear24x12,
}

/// How a structure's modes change with level: every mode follows the rule.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TwrLevelDesign {
    /// The frequency's fall at the reference amplitude, in half-power bandwidths of the
    /// small-signal mode (positive: it softens).
    pub drop_bandwidths: f64,
    /// The damping at the reference amplitude over the small-signal damping.
    pub damping_factor: f64,
}

impl TwrStructure {
    /// Every structure.
    pub const ALL: [TwrStructure; 8] = [
        TwrStructure::Linear4x4,
        TwrStructure::SofteningMild4x4,
        TwrStructure::SofteningModerate4x4,
        TwrStructure::Tall6x3,
        TwrStructure::Wide3x6,
        TwrStructure::BaseArticle5x4,
        TwrStructure::NearSingular4x4,
        TwrStructure::Linear24x12,
    ];

    /// The structure's name (`twr-linear-4x4`, ...).
    pub fn name(self) -> &'static str {
        match self {
            TwrStructure::Linear4x4 => "twr-linear-4x4",
            TwrStructure::SofteningMild4x4 => "twr-softening-4x4-mild",
            TwrStructure::SofteningModerate4x4 => "twr-softening-4x4-moderate",
            TwrStructure::Tall6x3 => "twr-tall-6x3",
            TwrStructure::Wide3x6 => "twr-wide-3x6",
            TwrStructure::BaseArticle5x4 => "twr-base-article-5x4",
            TwrStructure::NearSingular4x4 => "twr-near-singular-4x4",
            TwrStructure::Linear24x12 => "twr-linear-24x12",
        }
    }

    /// The structure with this name, if it is one of the set.
    pub fn from_name(name: &str) -> Option<TwrStructure> {
        TwrStructure::ALL.into_iter().find(|s| s.name() == name)
    }

    /// One line on what the structure is for.
    pub fn description(self) -> &'static str {
        match self {
            TwrStructure::Linear4x4 => {
                "A linear plate, 4 controls by 4 drives, nine lightly damped modes 24 Hz to 1.6 kHz, strongly cross-coupled, drive 2 reaching control 1 again 8 ms late."
            }
            TwrStructure::SofteningMild4x4 => {
                "The 4 x 4 plate softening: at its reference amplitude every resonance down a quarter of a half-power bandwidth, damping up 1.2 times."
            }
            TwrStructure::SofteningModerate4x4 => {
                "The 4 x 4 plate softening: at its reference amplitude every resonance down one half-power bandwidth, damping up 1.75 times."
            }
            TwrStructure::Tall6x3 => {
                "A linear plate, 6 controls by 3 drives: more responses than the drives can reach."
            }
            TwrStructure::Wide3x6 => {
                "A linear plate, 3 controls by 6 drives: more drives than the controls need."
            }
            TwrStructure::BaseArticle5x4 => {
                "The linear 4 x 4 plate as a base with an article on it, read by a fifth response for a limit channel; the article reads several times the base at its 230 Hz resonance."
            }
            TwrStructure::NearSingular4x4 => {
                "The linear 4 x 4 plate with one more mode, at 420 Hz, through which drives 3 and 4 act almost alike: nearly singular from 395 to 445 Hz."
            }
            TwrStructure::Linear24x12 => {
                "A linear plate, 24 controls by 12 drives, twenty modes: the module's largest size, for long records."
            }
        }
    }

    /// `(n_outputs, n_drives)`: every response (controls, then the article's limit
    /// response for the base and article) by the drives.
    pub fn dims(self) -> (usize, usize) {
        let l = layout(self);
        (l.outputs.len(), l.drives.len())
    }

    /// How many of the outputs are controls (the first ones).
    pub fn n_controls(self) -> usize {
        layout(self).n_controls
    }

    /// The outputs that are limit responses, after the controls.
    pub fn limit_outputs(self) -> std::ops::Range<usize> {
        self.n_controls()..self.dims().0
    }

    /// The rate the structure is stated at, Hz ([`TWR_RATE_HZ`]).
    pub fn rate_hz(self) -> f64 {
        TWR_RATE_HZ
    }

    /// The band the structure is calibrated over, Hz ([`TWR_BAND_HZ`]).
    pub fn band_hz(self) -> (f64, f64) {
        TWR_BAND_HZ
    }

    /// The full level: the rms, g, of the random every control plays (see the module
    /// docs).
    pub fn full_level_g_rms(self) -> f64 {
        layout(self).full_level_g_rms
    }

    /// The measurement noise on every response, g rms.
    pub fn noise_level(self) -> f64 {
        TWR_NOISE_FRACTION * self.full_level_g_rms()
    }

    /// The seed a station draws the measurement noise with, one per structure.
    pub fn noise_seed(self) -> u64 {
        0x5457_524E_4F49_5300 + self as u64
    }

    /// The level rule's design, `None` for a linear structure.
    pub fn level_design(self) -> Option<TwrLevelDesign> {
        match self {
            TwrStructure::SofteningMild4x4 => Some(TwrLevelDesign {
                drop_bandwidths: 0.25,
                damping_factor: 1.2,
            }),
            TwrStructure::SofteningModerate4x4 => Some(TwrLevelDesign {
                drop_bandwidths: 1.0,
                damping_factor: 1.75,
            }),
            _ => None,
        }
    }

    /// The delay of the path from drive `j` to output `i` at small signal, seconds: the
    /// step's delay, the output's own, and a delayed path's where there is one (the
    /// delayed path then runs beside the modes' path, which is not delayed by it).
    /// `(modal path, delayed path)`.
    pub fn path_delay_s(self, i: usize, j: usize) -> (f64, Option<f64>) {
        let p = self.linear_structure();
        let base = p.step_delay_samples() as f64 / TWR_RATE_HZ
            + p.output_delays_s.get(i).copied().unwrap_or(0.0);
        let extra = p
            .delayed_paths
            .iter()
            .find(|d| d.output == i && d.drive == j)
            .map(|d| base + d.delay_s);
        (base, extra)
    }

    /// The structure, linear (every mode's reference amplitude set by the calibration,
    /// no level rule).
    pub fn linear_structure(self) -> JointedPlant {
        let l = layout(self);
        let mut p = structure_of(&l);
        let sigmas = modal_rms_at_full_level(&p, l.n_controls, l.full_level_g_rms);
        for (m, s) in p.modes.iter_mut().zip(sigmas) {
            m.reference_amplitude = TWR_ENVELOPE_SIGMAS * s;
        }
        p
    }

    /// The structure itself, its level rules set.
    pub fn structure(self) -> JointedPlant {
        let mut p = self.linear_structure();
        if let Some(d) = self.level_design() {
            for m in &mut p.modes {
                m.level = Some(LevelRule {
                    drop: d.drop_bandwidths * 2.0 * m.zeta,
                    damping_gain: d.damping_factor - 1.0,
                    damping_exponent: 1.0,
                    damping_cap: 1.0,
                    ..LevelRule::linear()
                });
            }
        }
        p
    }

    /// Each drive's rms, V, when the small-signal structure plays the full level (from
    /// the same integral as the calibration).
    pub fn full_level_drive_rms(self) -> Vec<f64> {
        let l = layout(self);
        let p = structure_of(&l);
        full_level_integrals(&p, l.n_controls, l.full_level_g_rms).1
    }

    /// Build the structure with its name and geometry.
    pub fn build(self) -> NamedPlant {
        let l = layout(self);
        let z = [0.0, 0.0, 1.0];
        let at = |p: &[f64; 2]| Placement {
            position_m: [p[0] * TWR_HALF_WIDTH_M, p[1] * TWR_HALF_WIDTH_M, 0.0],
            direction: z,
        };
        let conditioning = match self {
            TwrStructure::NearSingular4x4 => Conditioning::Ill {
                band_hz: TWR_NEAR_SINGULAR_BAND_HZ,
                exceeds: 31.6,
            },
            TwrStructure::Linear24x12 => Conditioning::Well {
                band_hz: TWR_BAND_HZ,
                max: 2000.0,
            },
            _ => Conditioning::Well {
                band_hz: TWR_BAND_HZ,
                max: 100.0,
            },
        };
        NamedPlant {
            name: self.name().to_string(),
            model: PlantModel::Jointed(self.structure()),
            geometry: Geometry {
                inputs: l.outputs.iter().map(at).collect(),
                drives: l.drives.iter().map(at).collect(),
                reference_point_m: [0.0; 3],
            },
            conditioning,
            rigid_body: None,
        }
    }
}

/// The plate's half-width, m.
const TWR_HALF_WIDTH_M: f64 = 0.3;

/// A structure's recipe, positions in half-widths.
struct Layout {
    seed: u64,
    full_level_g_rms: f64,
    drives: Vec<[f64; 2]>,
    /// The controls, then any limit responses.
    outputs: Vec<[f64; 2]>,
    n_controls: usize,
    /// `(f_hz, zeta, shape index, weight)` per elastic mode: the weight scales the
    /// participation.
    modes: Vec<(f64, f64, usize, f64)>,
    /// The mass line at a drive's own point, g per volt.
    mass_line: f64,
    /// Generalized force per volt over modal mass, relative to the mass line.
    participation: f64,
    /// Each output's delay, s.
    delays_s: Vec<f64>,
    /// `(output, drive, gain over the mass line, delay s)`.
    paths: Vec<(usize, usize, f64, f64)>,
    /// `(f_hz, zeta, first output, shape on the article, shape on the base,
    /// participation over the mass line)`: the article's own mode.
    article: Option<(f64, f64, usize, f64, f64, f64)>,
    /// `(f_hz, zeta, participation over the mass line on drives 3 and 4)`: one mode
    /// through which those two drives act alike.
    twin: Option<(f64, f64, f64)>,
}

const PLATE_DRIVES: [[f64; 2]; 4] = [[0.8, 0.8], [-0.8, 0.8], [-0.8, -0.8], [0.8, -0.8]];
const PLATE_CONTROLS: [[f64; 2]; 4] = [[0.6, 0.75], [-0.75, 0.55], [-0.55, -0.7], [0.7, -0.6]];
const PLATE_MODES: [(f64, f64, usize, f64); 9] = [
    (24.0, 0.010, 0, 0.7),
    (58.0, 0.012, 1, 1.0),
    (102.0, 0.015, 2, 1.0),
    (176.0, 0.012, 3, 1.0),
    (290.0, 0.020, 4, 1.0),
    (450.0, 0.015, 5, 1.0),
    (700.0, 0.020, 6, 1.0),
    (1100.0, 0.025, 7, 1.0),
    (1600.0, 0.030, 8, 1.0),
];
/// Each control's delay on the plate, s: 0, 0.37, 1.62 and 2.85 samples at the rate.
const PLATE_DELAYS_S: [f64; 4] = [0.0, 45e-6, 198e-6, 348e-6];

fn layout(s: TwrStructure) -> Layout {
    let plate = Layout {
        seed: 0x5457_5200_0404_0001,
        full_level_g_rms: 1.0,
        drives: PLATE_DRIVES.to_vec(),
        outputs: PLATE_CONTROLS.to_vec(),
        n_controls: 4,
        modes: PLATE_MODES.to_vec(),
        mass_line: 6.0,
        participation: 0.3,
        delays_s: PLATE_DELAYS_S.to_vec(),
        // Drive 2 reaches control 1 again 8 ms late (65.536 samples).
        paths: vec![(0, 1, 0.5, 8e-3)],
        article: None,
        twin: None,
    };
    match s {
        TwrStructure::Linear4x4
        | TwrStructure::SofteningMild4x4
        | TwrStructure::SofteningModerate4x4 => plate,
        TwrStructure::Tall6x3 => Layout {
            seed: 0x5457_5200_0603_0001,
            drives: vec![[0.8, 0.8], [-0.8, 0.4], [0.2, -0.8]],
            outputs: vec![
                [0.6, 0.7],
                [-0.7, 0.3],
                [0.1, -0.6],
                [0.0, 0.0],
                [-0.5, -0.6],
                [0.7, -0.2],
            ],
            n_controls: 6,
            delays_s: vec![0.0, 0.1e-3, 0.2e-3, 0.3e-3, 0.4e-3, 0.5e-3],
            paths: vec![(0, 2, 0.4, 6e-3)],
            ..plate
        },
        TwrStructure::Wide3x6 => Layout {
            seed: 0x5457_5200_0306_0001,
            drives: vec![
                [0.8, 0.8],
                [-0.8, 0.4],
                [0.2, -0.8],
                [-0.1, 0.1],
                [-0.6, -0.7],
                [0.8, -0.2],
            ],
            outputs: vec![[0.6, 0.7], [-0.7, 0.3], [0.1, -0.6]],
            n_controls: 3,
            delays_s: vec![0.0, 0.15e-3, 0.4e-3],
            paths: vec![(1, 4, 0.4, 5e-3)],
            ..plate
        },
        TwrStructure::BaseArticle5x4 => Layout {
            seed: 0x5457_5200_0504_0001,
            outputs: [PLATE_CONTROLS.as_slice(), &[[0.05, 0.1]]].concat(),
            delays_s: [PLATE_DELAYS_S.as_slice(), &[0.27e-3]].concat(),
            article: Some((230.0, 0.015, 4, 1.0, 0.2, 0.2)),
            ..plate
        },
        TwrStructure::NearSingular4x4 => Layout {
            twin: Some((420.0, 0.01, 1.0)),
            ..plate
        },
        TwrStructure::Linear24x12 => {
            // Drives on a 4 x 3 grid, controls on a 6 x 4 grid between them.
            let grid = |nx: usize, ny: usize, inset: f64| -> Vec<[f64; 2]> {
                (0..ny)
                    .flat_map(|y| {
                        (0..nx).map(move |x| {
                            let at = |k: usize, n: usize| {
                                -inset + 2.0 * inset * k as f64 / (n - 1) as f64
                            };
                            [at(x, nx), at(y, ny)]
                        })
                    })
                    .collect()
            };
            let n_modes = 20;
            let modes = (0..n_modes)
                .map(|k| {
                    let f = 20.0 * (1800.0f64 / 20.0).powf(k as f64 / (n_modes - 1) as f64);
                    (f, 0.012 + 0.0008 * k as f64, k, 1.0)
                })
                .collect();
            Layout {
                seed: 0x5457_5200_180C_0001,
                drives: grid(4, 3, 0.8),
                outputs: grid(6, 4, 0.7),
                n_controls: 24,
                modes,
                participation: 0.2,
                delays_s: (0..24).map(|i| i as f64 * 37.1e-6).collect(),
                paths: vec![(0, 5, 0.4, 7e-3)],
                ..plate
            }
        }
    }
}

/// The plate's shapes: the eight of the other sets, then products of sines and cosines.
fn shape_of(k: usize, x: f64, y: f64) -> f64 {
    if k < 8 {
        plate_shape(k, x, y)
    } else {
        let (a, b) = (0.5 + 0.5 * (k % 4) as f64, 0.5 + 0.5 * (k / 4) as f64);
        (PI * a * x + 0.3 * k as f64).sin() * (PI * b * y + 0.7 * k as f64).cos()
    }
}

/// A structure as a linear jointed structure, every reference amplitude 1.
fn structure_of(l: &Layout) -> JointedPlant {
    let (n_out, n_d) = (l.outputs.len(), l.drives.len());
    let mut rng = Xorshift64::new(l.seed);
    // Each shape value moved by a seeded tenth so no two structures share a symmetry by
    // accident.
    let mut shape = |k: usize, p: &[f64; 2]| shape_of(k, p[0], p[1]) + 0.1 * rng.next_gaussian();
    let mut modes: Vec<JointedMode> = l
        .modes
        .iter()
        .map(|&(f_hz, zeta, k, weight)| JointedMode {
            f_hz,
            zeta,
            input_shape: l
                .drives
                .iter()
                .map(|p| weight * l.participation * l.mass_line * shape(k, p))
                .collect(),
            output_shape: l.outputs.iter().map(|p| shape(k, p)).collect(),
            reference_amplitude: 1.0,
            level: None,
        })
        .collect();
    if let Some((f_hz, zeta, first, on_article, on_base, part)) = l.article {
        modes.push(JointedMode {
            f_hz,
            zeta,
            input_shape: vec![part * l.mass_line; n_d],
            output_shape: (0..n_out)
                .map(|i| if i >= first { on_article } else { on_base })
                .collect(),
            reference_amplitude: 1.0,
            level: None,
        });
    }
    if let Some((f_hz, zeta, part)) = l.twin {
        let output_shape = (0..n_out).map(|i| [1.0, -0.6, 0.8, -0.4][i % 4]).collect();
        modes.push(JointedMode {
            f_hz,
            zeta,
            input_shape: (0..n_d)
                .map(|j| if j >= 2 { part * l.mass_line } else { 0.0 })
                .collect(),
            output_shape,
            reference_amplitude: 1.0,
            level: None,
        });
    }
    // The mass line: each output moves most with the drive nearest it.
    let residual = l
        .outputs
        .iter()
        .flat_map(|c| {
            l.drives.iter().map(move |d| {
                let d2 = (c[0] - d[0]).powi(2) + (c[1] - d[1]).powi(2);
                l.mass_line * (-d2).exp()
            })
        })
        .collect();
    JointedPlant {
        residual,
        output_delays_s: l.delays_s.clone(),
        delayed_paths: l
            .paths
            .iter()
            .map(|&(output, drive, g, delay_s)| DelayedPath {
                output,
                drive,
                gain: g * l.mass_line,
                delay_s,
            })
            .collect(),
        step: JointedStep::equalized(TWR_BAND_HZ.1),
        ..JointedPlant::new(n_out, n_d, modes)
    }
}

/// The calibration's log grid over the band.
fn calibration_grid() -> Vec<f64> {
    let (lo, hi) = TWR_BAND_HZ;
    (0..TWR_CALIBRATION_LINES)
        .map(|k| lo * (hi / lo).powf(k as f64 / (TWR_CALIBRATION_LINES - 1) as f64))
        .collect()
}

/// Each mode's rms modal displacement at full level.
fn modal_rms_at_full_level(p: &JointedPlant, nc: usize, level: f64) -> Vec<f64> {
    full_level_integrals(p, nc, level).0
}

/// `(each mode's rms modal displacement, each drive's rms)` when the small-signal
/// structure's controls play the full level: flat random over the band at `level` rms
/// on every control, independent, through the pseudo-inverse of the controlled rows.
fn full_level_integrals(p: &JointedPlant, nc: usize, level: f64) -> (Vec<f64>, Vec<f64>) {
    let f = calibration_grid();
    let h = p.frf_at_envelope(&f, TWR_RATE_HZ, &vec![0.0; p.modes.len()]);
    let n_d = p.n_drives;
    let mut hc = MatrixStack::zeros(f.len(), nc, n_d);
    for k in 0..f.len() {
        for i in 0..nc {
            for j in 0..n_d {
                hc.set(k, i, j, h.get(k, i, j));
            }
        }
    }
    let (inv, _) = linalg::pinv(&hc, linalg::Regularization::None).expect("a finite response");
    // One-sided spectrum of each control, g^2 per Hz.
    let s = level * level / (TWR_BAND_HZ.1 - TWR_BAND_HZ.0);
    let mut modal = vec![0.0; p.modes.len()];
    let mut drive = vec![0.0; n_d];
    for k in 0..f.len() {
        // The trapezoid's width at line k.
        let df = 0.5 * (f[(k + 1).min(f.len() - 1)] - f[k.saturating_sub(1)]);
        let om = TAU * f[k];
        for (acc, m) in modal.iter_mut().zip(&p.modes) {
            let w = TAU * m.f_hz;
            let x = C64::new(1.0, 0.0) / C64::new(w * w - om * om, 2.0 * m.zeta * w * om);
            let power: f64 = (0..nc)
                .map(|i| {
                    (0..n_d)
                        .fold(C64::new(0.0, 0.0), |a, j| {
                            a + inv.get(k, j, i) * m.input_shape[j]
                        })
                        .norm_sqr()
                })
                .sum();
            *acc += s * power * x.norm_sqr() * df;
        }
        for (acc, j) in drive.iter_mut().zip(0..n_d) {
            let power: f64 = (0..nc).map(|i| inv.get(k, j, i).norm_sqr()).sum();
            *acc += s * power * df;
        }
    }
    (
        modal.into_iter().map(f64::sqrt).collect(),
        drive.into_iter().map(f64::sqrt).collect(),
    )
}
