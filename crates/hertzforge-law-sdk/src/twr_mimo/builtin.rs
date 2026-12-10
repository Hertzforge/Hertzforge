//! The declarations of the built-in MIMO TWR laws (`matrix`, `gradient`,
//! `paired`, `followed`, `tempered`): their names, parameters, values, shapes, whether they change
//! their model, the longest record and whether they accept a segmented call,
//! as plain data, and the one constructor ([`config`], [`Config::build`])
//! that the law files and the controller's native laws both call, so a
//! parameter means the same mathematics on either side. A law of your own
//! does not need this module.
//!
//! The defaults here are not all the law math's own. `gradient` and `paired`
//! declare the law math's [`GradientParams::default`] and
//! [`PairedParams::with_pairing`]. `matrix`, `followed` and `tempered` declare
//! the owner's defaults instead (2026-11-29 and 2026-11-30), the values the
//! tuning study and screen ran with: gain 0.25 (the law math's
//! [`MatrixParams::default`] has 0.5), Tikhonov floor 0.01 (0.05 in the law
//! math) and growth limits 120, 120 and 40 dB ([`MATRIX_GROWTH_LIMITS`]; the
//! law math's [`GrowthLimits`] default is 6, 6 and 40). Two knobs
//! have no default in the law math and are set here: the condition limit
//! used when truncation is chosen (1000) and the pairing of `paired`
//! (`spread`, the pairing the law math's own parity vectors use; on a square
//! setup it is drive j with control j). The other parameters of `followed`
//! and `tempered` are [`FollowedParams::default`] and [`TemperedParams::default`].

use super::{
    math, Context, GrowthLimits, Inputs, ManifestBuilder, MimoTwrManifest, Model, Outputs,
    PlayKind, RecordLaw, Refusal, Regularization, Setup, Shape, Step, ALL_SHAPES, CLAMPED_LINES,
    CORRECTED_LINES, DROPPED_LINES, MAX_RECORD_LEN, PEAK_SCALE,
};
use crate::Params;
use math::followed::{FollowedLaw, FollowedParams, ModelUpdate, Span};
use math::gradient::{GradientLaw, GradientParams};
use math::matrix::{MatrixLaw, MatrixParams};
use math::paired::{PairedLaw, PairedParams};
use math::tempered::{TemperedLaw, TemperedParams, TemperedStep};

pub use crate::shock_mimo::builtin::{Knob, ParamDecl, ValueDecl};

/// Who the built-in laws are credited to in their manifests.
pub const AUTHOR: &str = "Hertzforge contributors";

/// A built-in law's declaration.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LawDecl {
    /// The catalog id.
    pub id: &'static str,
    /// The manifest name.
    pub name: &'static str,
    /// The law's version.
    pub version: &'static str,
    /// One paragraph on what it does, with its stated limit.
    pub summary: &'static str,
    /// The shapes it accepts.
    pub shapes: &'static [Shape],
    /// Whether it changes its model as the run goes.
    pub changes_model: bool,
    /// The longest record it accepts, frames.
    pub max_record_len: usize,
    /// Whether it accepts a segmented call.
    pub segmented: bool,
    /// Its parameters.
    pub params: &'static [ParamDecl],
    /// The values it reports.
    pub values: &'static [ValueDecl],
}

impl LawDecl {
    /// The keys of the values it reports, in order.
    pub fn value_keys(&self) -> Vec<&'static str> {
        self.values.iter().map(|v| v.key).collect()
    }

    /// The law's manifest.
    pub fn manifest(&self) -> MimoTwrManifest {
        let mut b = ManifestBuilder::new(self.name, self.version)
            .author(AUTHOR)
            .summary(self.summary)
            .shapes(self.shapes)
            .changes_model(self.changes_model)
            .max_record_len(self.max_record_len as u32)
            .segmented(self.segmented);
        for p in self.params {
            b = match p.knob {
                Knob::Number {
                    unit,
                    min,
                    max,
                    step,
                    default,
                } => b.number(p.key, p.label, unit, p.help, min, max, step, default),
                Knob::Integer {
                    unit,
                    min,
                    max,
                    default,
                } => b.integer(p.key, p.label, unit, p.help, min, max, default),
                Knob::Toggle(d) => b.toggle(p.key, p.label, p.help, d),
                Knob::Choice { options, default } => {
                    b.choice(p.key, p.label, p.help, options, default)
                }
            };
        }
        for v in self.values {
            b = b.value(v.key, v.label, v.unit, v.help);
        }
        b.build()
    }
}

const fn number(min: f64, max: f64, step: f64, default: f64, unit: &'static str) -> Knob {
    Knob::Number {
        unit,
        min,
        max,
        step,
        default,
    }
}

/// The parameter keys every built-in law shares.
pub const GAIN_KEY: &str = "gain";
/// The first drive's back-off.
pub const START_SCALE_KEY: &str = "start_scale_db";
/// The per-line growth clamp.
pub const MAX_LINE_GROWTH_KEY: &str = "max_db_per_play";
/// The per-drive peak growth clamp.
pub const MAX_PEAK_GROWTH_KEY: &str = "max_peak_db_per_play";
/// The base a line may always grow from.
pub const GROWTH_FLOOR_KEY: &str = "growth_floor_db";

const GAIN: ParamDecl = ParamDecl {
    key: GAIN_KEY,
    label: "Gain",
    help: "The share of each play's correction applied to the next drive, 0.05 to 1. Lower is \
           slower and more forgiving of an identification error.",
    knob: number(0.05, 1.0, 0.01, 0.5, ""),
};
/// `matrix`'s gain: the owner's default (2026-11-29) is 0.25.
const MATRIX_GAIN: ParamDecl = ParamDecl {
    knob: number(0.05, 1.0, 0.01, 0.25, ""),
    ..GAIN
};
const START_SCALE: ParamDecl = ParamDecl {
    key: START_SCALE_KEY,
    label: "First drive scale",
    help: "The first drive's back-off from the model's inverse of the reference, dB.",
    knob: number(-12.0, 0.0, 0.5, 0.0, "dB"),
};
const MAX_LINE_GROWTH: ParamDecl = ParamDecl {
    key: MAX_LINE_GROWTH_KEY,
    label: "Line growth limit",
    help: "The most a line's drive may grow in one play, dB, across the drives together.",
    knob: number(1.0, 9.0, 0.5, 6.0, "dB"),
};
const MAX_PEAK_GROWTH: ParamDecl = ParamDecl {
    key: MAX_PEAK_GROWTH_KEY,
    label: "Peak growth limit",
    help: "The most each drive's peak may grow in one play, dB.",
    knob: number(1.0, 12.0, 0.5, 6.0, "dB"),
};
const GROWTH_FLOOR: ParamDecl = ParamDecl {
    key: GROWTH_FLOOR_KEY,
    label: "Growth floor",
    help: "How far under the drive's largest line a line may always grow to, dB, so a line \
           the mask has just admitted is not held at zero.",
    knob: number(10.0, 120.0, 1.0, 40.0, "dB"),
};

/// `matrix`'s growth limits by default: 120 dB a line, 120 dB a peak (where
/// neither binds) and a 40 dB floor, the values its tuning study and screen
/// ran with (the owner's ruling, 2026-11-30). The engine's own drive guards
/// still bound every play. `followed`, `matrix` with a model that moves,
/// and `tempered`, `matrix` with a tempered gain, declare the same;
/// `gradient` and `paired` keep the law math's 6, 6 and 40.
pub const MATRIX_GROWTH_LIMITS: GrowthLimits = GrowthLimits {
    max_db_per_play: 120.0,
    max_peak_db_per_play: 120.0,
    floor_db: 40.0,
};
const MATRIX_LINE_GROWTH: ParamDecl = ParamDecl {
    knob: number(1.0, 120.0, 0.5, MATRIX_GROWTH_LIMITS.max_db_per_play, "dB"),
    ..MAX_LINE_GROWTH
};
const MATRIX_PEAK_GROWTH: ParamDecl = ParamDecl {
    knob: number(
        1.0,
        120.0,
        0.5,
        MATRIX_GROWTH_LIMITS.max_peak_db_per_play,
        "dB",
    ),
    ..MAX_PEAK_GROWTH
};
const MATRIX_GROWTH_FLOOR: ParamDecl = ParamDecl {
    knob: number(10.0, 120.0, 1.0, MATRIX_GROWTH_LIMITS.floor_db, "dB"),
    ..GROWTH_FLOOR
};

const CORRECTED: ValueDecl = ValueDecl {
    key: CORRECTED_LINES,
    label: "Lines corrected",
    unit: "",
    help: "Record lines the law changed on this call.",
};
const CLAMPED: ValueDecl = ValueDecl {
    key: CLAMPED_LINES,
    label: "Lines clamped",
    unit: "",
    help: "Record lines whose growth hit the line growth limit on this call.",
};
const PEAK: ValueDecl = ValueDecl {
    key: PEAK_SCALE,
    label: "Peak scale",
    unit: "",
    help: "The smallest factor a drive's step was scaled by to meet the peak growth limit, 1 \
           where none was.",
};
const DROPPED: ValueDecl = ValueDecl {
    key: DROPPED_LINES,
    label: "Lines dropped",
    unit: "",
    help: "Record lines in the band the law left uncorrected on this call because the \
           identification's matrix there gives no inverse; the drive in force is kept there.",
};
const VALUES: [ValueDecl; 4] = [CORRECTED, CLAMPED, PEAK, DROPPED];

/// The condition limit a truncated inverse takes by default. The law math
/// states no default for it.
pub const DEFAULT_CONDITION_LIMIT: f64 = 1000.0;

/// `matrix`: the correction through the regularized inverse of the model,
/// line by line. The default.
pub const MATRIX: LawDecl = LawDecl {
    id: "matrix",
    name: "matrix",
    version: "0.1.0",
    summary: "Corrects the drive between plays by D+ = D + g Z (R - Y) on every trusted line in \
              the band, Z the regularized inverse of the identification there (the inverse on a \
              square setup, weighted least squares with more controls than drives, least norm \
              with more drives), with a growth limit per line and on each drive's peak. Its \
              limit: it inverts the model taken at the identification level, so on a structure \
              that changes with level it corrects toward that level's structure.",
    shapes: &ALL_SHAPES,
    changes_model: false,
    max_record_len: MAX_RECORD_LEN,
    segmented: true,
    params: &[
        MATRIX_GAIN,
        ParamDecl {
            key: "regularization",
            label: "Regularization",
            help: "`tikhonov` shrinks every direction by s / (s^2 + mu^2), mu the floor times the \
                   band's largest singular value; `truncate` drops the directions under the \
                   largest over the condition limit.",
            knob: Knob::Choice {
                options: &["tikhonov", "truncate"],
                default: "tikhonov",
            },
        },
        ParamDecl {
            key: "floor",
            label: "Tikhonov floor",
            help: "With `tikhonov`, mu as a fraction of the band's largest singular value, 0.01 \
                   to 0.3.",
            // The owner's default (2026-11-29).
            knob: number(0.01, 0.3, 0.01, 0.01, ""),
        },
        ParamDecl {
            key: "floor_relative_to",
            label: "Floor relative to",
            help: "With `tikhonov`, what the floor is a fraction of: `band`, the band's largest \
                   singular value, one mu on every line; or `line`, each line's own largest, so \
                   a weak line is regularized relative to itself.",
            knob: Knob::Choice {
                options: &["band", "line"],
                default: "band",
            },
        },
        ParamDecl {
            key: "condition_limit",
            label: "Condition limit",
            help: "With `truncate`, the largest ratio of the largest singular value to one kept, \
                   10 to 10000.",
            knob: number(10.0, 10_000.0, 10.0, DEFAULT_CONDITION_LIMIT, ""),
        },
        START_SCALE,
        MATRIX_LINE_GROWTH,
        MATRIX_PEAK_GROWTH,
        MATRIX_GROWTH_FLOOR,
    ],
    values: &VALUES,
};

/// `gradient`: the step along the model's adjoint; no inverse is formed.
pub const GRADIENT: LawDecl = LawDecl {
    id: "gradient",
    name: "gradient",
    version: "0.1.0",
    summary: "Corrects the drive between plays by D+ = D + g a H^H W (R - Y) on every trusted \
              line in the band, a = 1 / s_max^2 of the weighted line, so no inverse is formed \
              and nothing is amplified where the setup is ill-conditioned. Its limit: it is \
              slow in the model's weak directions and may need many plays to reach a reference \
              whose content lies there.",
    shapes: &ALL_SHAPES,
    changes_model: false,
    max_record_len: MAX_RECORD_LEN,
    segmented: true,
    params: &[
        GAIN,
        START_SCALE,
        MAX_LINE_GROWTH,
        MAX_PEAK_GROWTH,
        GROWTH_FLOOR,
    ],
    values: &VALUES,
};

/// The names of `paired`'s pairing rules.
pub const PAIRINGS: [&str; 2] = ["in_order", "spread"];

/// `paired`: each drive corrected from one control through that pair's own
/// response. The contributor's template.
pub const PAIRED: LawDecl = LawDecl {
    id: "paired",
    name: "paired",
    version: "0.1.0",
    summary: "Corrects each drive between plays from one paired control through that pair's own \
              response, G = conj(H) / (|H|^2 + eps), with no cross terms. Square and tall \
              setups; a setup with more drives than controls is refused. Its limit: on a \
              structure whose drives couple strongly into each other's controls the pairs work \
              against each other and it does not converge.",
    shapes: &[Shape::Square, Shape::Tall],
    changes_model: false,
    max_record_len: MAX_RECORD_LEN,
    segmented: true,
    params: &[
        GAIN,
        ParamDecl {
            key: "floor",
            label: "Pair floor",
            help: "eps of each pair as a fraction of that pair's largest response in the band, \
                   squared, 0.01 to 0.3.",
            knob: number(0.01, 0.3, 0.01, 0.05, ""),
        },
        ParamDecl {
            key: "pairing",
            label: "Pairing",
            help: "Which control each drive is paired with: `in_order` pairs drive j with control \
                   j; `spread` pairs drive j with control j x controls / drives, spreading the \
                   drives over the controls of a tall setup. The same on a square setup.",
            knob: Knob::Choice {
                options: &PAIRINGS,
                default: "spread",
            },
        },
        START_SCALE,
        MAX_LINE_GROWTH,
        MAX_PEAK_GROWTH,
        GROWTH_FLOOR,
    ],
    values: &VALUES,
};

/// The key of the count of grid lines `followed` moved by the one-play
/// estimate.
pub const ONE_PLAY_LINES: &str = "one_play_lines";
/// The key of the count of grid lines `followed` moved by the two-play
/// estimate.
pub const TWO_PLAY_LINES: &str = "two_play_lines";

/// `followed`: `matrix` with its model moved toward what the plays measured.
pub const FOLLOWED: LawDecl = LawDecl {
    id: "followed",
    name: "followed",
    version: "0.1.0",
    summary: "Corrects the drive as matrix does, D+ = D + g Z (R - Y), through a model that \
              follows the plays: after each play the model on the band's grid lines moves a \
              share (the update ratio) toward the response the play measured, from the play \
              alone where its drives are independent enough and from the change between two \
              plays at one rung where they are not. Under a segmented call the model moves \
              once per play, after the last segment, so each segment is corrected through \
              the model the last play left. Its limit: it learns only on lines the plays \
              excite, it needs the measurement noise stated (it is a parameter), and a \
              model moved by noise or distortion corrects toward the wrong structure.",
    shapes: &ALL_SHAPES,
    changes_model: true,
    max_record_len: MAX_RECORD_LEN,
    segmented: true,
    params: &[
        MATRIX_GAIN,
        ParamDecl {
            key: "floor",
            label: "Tikhonov floor",
            help: "mu as a fraction of the band's largest singular value of the model in \
                   force, 0.01 to 0.3, recomputed each time the model moves.",
            knob: number(0.01, 0.3, 0.01, 0.01, ""),
        },
        ParamDecl {
            key: "update_ratio",
            label: "Update ratio",
            help: "How far the model moves toward each play's measurement, 0 to 0.5. At 0 the \
                   law is matrix.",
            knob: number(0.0, 0.5, 0.01, 0.25, ""),
        },
        ParamDecl {
            key: "condition_limit",
            label: "Condition limit",
            help: "The largest condition number of a play's drive spectral matrix on a grid \
                   line for the model to be moved from that play alone, 10 to 10000.",
            knob: number(10.0, 10_000.0, 10.0, DEFAULT_CONDITION_LIMIT, ""),
        },
        ParamDecl {
            key: "noise_multiple",
            label: "Noise multiple",
            help: "How many times the drive noise a change of drive between two plays must be \
                   before the model is moved from the change, 1 to 100.",
            knob: number(1.0, 100.0, 1.0, 10.0, ""),
        },
        ParamDecl {
            key: "noise_db",
            label: "Measurement noise",
            help: "The noise on every control, dB under the reference's rms, -120 to -20. The \
                   two-play estimate is made only where the drive change stands above it.",
            knob: number(-120.0, -20.0, 1.0, -60.0, "dB"),
        },
        START_SCALE,
        MATRIX_LINE_GROWTH,
        MATRIX_PEAK_GROWTH,
        MATRIX_GROWTH_FLOOR,
    ],
    values: &[
        CORRECTED,
        CLAMPED,
        PEAK,
        DROPPED,
        ValueDecl {
            key: ONE_PLAY_LINES,
            label: "Lines moved by one play",
            unit: "",
            help: "Grid lines in the band whose model moved toward the last play's own \
                   measurement; reported on the call that moved the model.",
        },
        ValueDecl {
            key: TWO_PLAY_LINES,
            label: "Lines moved by two plays",
            unit: "",
            help: "Grid lines whose model moved from the change between the last two plays at \
                   the rung; reported on the call that moved the model.",
        },
    ],
};

/// The key of the count of bands `tempered` gave their best drive back.
pub const STEP_BACK_BANDS: &str = "step_back_bands";
/// The key of `tempered`'s mean gain over the lines it corrected.
pub const MEAN_GAIN: &str = "mean_gain";

/// `tempered`: `matrix` whose gain is tempered line by line, with a step
/// back where a band's error grew.
pub const TEMPERED: LawDecl = LawDecl {
    id: "tempered",
    name: "tempered",
    version: "0.1.0",
    summary: "Corrects the drive as matrix does, D+ = D + g Z (R - Y), with the gain set on \
              each line: lowered where the identification's coherence is under the margin \
              (none at the setup's coherence floor), halved on a grid line after each play whose error grew there and \
              raised again by 1.5 after one whose error fell. In each third-octave band it \
              keeps the drive of the play with the least error at the rung, and gives the \
              band that drive back when its error rises more than the step back over it. \
              Under a segmented call each segment keeps its own rule. Its limit: it guards \
              against the error growing on a structure unlike its identification; it does \
              not correct toward that structure, and where every line's error falls it is \
              matrix.",
    shapes: &ALL_SHAPES,
    changes_model: false,
    max_record_len: MAX_RECORD_LEN,
    segmented: true,
    params: &[
        MATRIX_GAIN,
        ParamDecl {
            key: "floor",
            label: "Tikhonov floor",
            help: "mu as a fraction of the band's largest singular value of the identification, \
                   0.01 to 0.3.",
            knob: number(0.01, 0.3, 0.01, 0.01, ""),
        },
        ParamDecl {
            key: "margin_full",
            label: "Full-gain coherence",
            help: "The identification's multiple coherence from which a line gets the full \
                   gain, 0.85 to 1, over the setup's coherence floor. Under it the gain falls \
                   in proportion, to none at that floor (0.8 when the setup states none); a \
                   line's coherence is the lowest of the weighted controls' there.",
            knob: number(0.85, 1.0, 0.01, 0.95, ""),
        },
        ParamDecl {
            key: "step_back_db",
            label: "Step back",
            help: "How far a third-octave band's error power may rise over the least it has had \
                   at the rung before the band is given that play's drive back, dB, 0.1 to 6.",
            knob: number(0.1, 6.0, 0.1, 1.0, "dB"),
        },
        START_SCALE,
        MATRIX_LINE_GROWTH,
        MATRIX_PEAK_GROWTH,
        MATRIX_GROWTH_FLOOR,
    ],
    values: &[
        CORRECTED,
        CLAMPED,
        PEAK,
        DROPPED,
        ValueDecl {
            key: STEP_BACK_BANDS,
            label: "Bands stepped back",
            unit: "",
            help: "Third-octave bands given back the drive of their best play at the rung on \
                   the last call.",
        },
        ValueDecl {
            key: MEAN_GAIN,
            label: "Mean gain",
            unit: "",
            help: "The gain used, averaged over the lines the last call corrected; the gain \
                   setting where nothing tempered it.",
        },
    ],
};

/// Every built-in law, the default (`matrix`) first.
pub const ALL: [LawDecl; 5] = [MATRIX, GRADIENT, PAIRED, FOLLOWED, TEMPERED];

/// The declaration with catalog id `id`.
pub fn decl(id: &str) -> Option<&'static LawDecl> {
    ALL.iter().find(|d| d.id == id)
}

/// The default value of every parameter of `decl`, as a law receives it.
pub fn defaults(decl: &LawDecl) -> Params {
    use crate::{Param, ParamValue};
    Params(
        decl.params
            .iter()
            .map(|p| Param {
                key: p.key.into(),
                value: match p.knob {
                    Knob::Number { default, .. } => ParamValue::Number(default),
                    Knob::Integer { default, .. } => ParamValue::Integer(default),
                    Knob::Toggle(d) => ParamValue::Toggle(d),
                    Knob::Choice { default, .. } => ParamValue::Choice(default.into()),
                },
            })
            .collect(),
    )
}

/// The pairing a rule gives `controls x drives`: for each drive, its control.
pub fn pairing(rule: Pairing, controls: usize, drives: usize) -> Vec<usize> {
    (0..drives)
        .map(|j| match rule {
            Pairing::InOrder => j,
            Pairing::Spread => j * controls / drives,
        })
        .collect()
}

/// How `paired` pairs drives with controls.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Pairing {
    /// Drive j with control j.
    InOrder,
    /// Drive j with control `j x controls / drives`.
    Spread,
}

/// `paired`'s parameters before the setup's sizes are known.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct PairedConfig {
    /// `g`.
    pub gain: f64,
    /// The pair floor.
    pub floor: f64,
    /// The first drive's back-off, dB.
    pub start_scale_db: f64,
    /// The growth clamps.
    pub limits: GrowthLimits,
    /// The pairing rule.
    pub pairing: Pairing,
}

impl PairedConfig {
    /// The law math's parameters for `controls x drives`.
    pub fn params(&self, controls: usize, drives: usize) -> PairedParams {
        PairedParams {
            gain: self.gain,
            floor: self.floor,
            start_scale_db: self.start_scale_db,
            limits: self.limits,
            pairing: pairing(self.pairing, controls, drives),
        }
    }
}

/// A built-in law's parameters, read from checked values.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Config {
    /// `matrix`.
    Matrix(MatrixParams),
    /// `gradient`.
    Gradient(GradientParams),
    /// `paired`.
    Paired(PairedConfig),
    /// `followed`.
    Followed(FollowedParams),
    /// `tempered`.
    Tempered(TemperedParams),
}

fn limits(p: &Params) -> Result<GrowthLimits, String> {
    Ok(GrowthLimits {
        max_db_per_play: p.number(MAX_LINE_GROWTH_KEY)?,
        max_peak_db_per_play: p.number(MAX_PEAK_GROWTH_KEY)?,
        floor_db: p.number(GROWTH_FLOOR_KEY)?,
    })
}

/// The parameters of the built-in law `id` from `p`, every declared key
/// present (checked by the host, or [`defaults`] with changes).
pub fn config(id: &str, p: &Params) -> Result<Config, String> {
    Ok(match id {
        "matrix" => Config::Matrix(MatrixParams {
            gain: p.number(GAIN_KEY)?,
            regularization: match p.choice("regularization")? {
                "truncate" => Regularization::Truncate {
                    condition_limit: p.number("condition_limit")?,
                },
                _ => match p.choice("floor_relative_to")? {
                    "line" => Regularization::TikhonovLine {
                        floor: p.number("floor")?,
                    },
                    _ => Regularization::Tikhonov {
                        floor: p.number("floor")?,
                    },
                },
            },
            start_scale_db: p.number(START_SCALE_KEY)?,
            limits: limits(p)?,
        }),
        "gradient" => Config::Gradient(GradientParams {
            gain: p.number(GAIN_KEY)?,
            start_scale_db: p.number(START_SCALE_KEY)?,
            limits: limits(p)?,
        }),
        "paired" => Config::Paired(PairedConfig {
            gain: p.number(GAIN_KEY)?,
            floor: p.number("floor")?,
            start_scale_db: p.number(START_SCALE_KEY)?,
            limits: limits(p)?,
            pairing: match p.choice("pairing")? {
                "spread" => Pairing::Spread,
                _ => Pairing::InOrder,
            },
        }),
        "followed" => Config::Followed(FollowedParams {
            gain: p.number(GAIN_KEY)?,
            floor: p.number("floor")?,
            update_ratio: p.number("update_ratio")?,
            condition_limit: p.number("condition_limit")?,
            noise_multiple: p.number("noise_multiple")?,
            noise_db: p.number("noise_db")?,
            start_scale_db: p.number(START_SCALE_KEY)?,
            limits: limits(p)?,
        }),
        "tempered" => Config::Tempered(TemperedParams {
            gain: p.number(GAIN_KEY)?,
            floor: p.number("floor")?,
            margin_full: p.number("margin_full")?,
            step_back_db: p.number("step_back_db")?,
            start_scale_db: p.number(START_SCALE_KEY)?,
            limits: limits(p)?,
        }),
        other => return Err(format!("no built-in MIMO TWR law has the id `{other}`")),
    })
}

impl Config {
    /// The declaration of the law these parameters are for.
    pub fn decl(&self) -> &'static LawDecl {
        match self {
            Config::Matrix(_) => &MATRIX,
            Config::Gradient(_) => &GRADIENT,
            Config::Paired(_) => &PAIRED,
            Config::Followed(_) => &FOLLOWED,
            Config::Tempered(_) => &TEMPERED,
        }
    }

    /// Build the law for a model and context. A refusal is named. A law that
    /// reads the setup's coherence floor (`followed`, `tempered`) takes its
    /// default 0.8, and `tempered` is built without a coherence: its margin
    /// is 1 everywhere ([`Config::build_with`] gives them the setup's).
    pub fn build(&self, model: &Model, ctx: &Context) -> Result<BuiltLaw, Refusal> {
        self.build_with(model, ctx, None, None)
    }

    /// [`Config::build`] with each control's multiple coherence on the
    /// model's grid, `controls x lines`, and the coherence floor the trust
    /// mask was drawn at, for the laws that read them (`tempered` the
    /// coherence and the floor, its margin zero at that floor; `followed`
    /// the floor, whose one-play estimate uses no control's row under it;
    /// each takes its default 0.8 where none is
    /// given); the others ignore them.
    pub fn build_with(
        &self,
        model: &Model,
        ctx: &Context,
        coherence: Option<&[f64]>,
        coherence_floor: Option<f64>,
    ) -> Result<BuiltLaw, Refusal> {
        Ok(match self {
            Config::Matrix(p) => BuiltLaw::Matrix(Box::new(MatrixLaw::new(model, ctx, *p)?)),
            Config::Gradient(p) => BuiltLaw::Gradient(Box::new(GradientLaw::new(model, ctx, *p)?)),
            Config::Paired(p) => BuiltLaw::Paired(Box::new(PairedLaw::new(
                model,
                ctx,
                p.params(model.controls, model.drives),
            )?)),
            Config::Followed(p) => {
                let law = FollowedLaw::new(model, ctx, *p)?;
                let law = match coherence_floor {
                    Some(f) => law.with_trust_floor(f)?,
                    None => law,
                };
                BuiltLaw::Followed(Box::new(law))
            }
            Config::Tempered(p) => {
                let law = TemperedLaw::new(model, ctx, coherence, *p)?;
                let law = match coherence_floor {
                    Some(f) => law.with_trust_floor(f)?,
                    None => law,
                };
                BuiltLaw::Tempered(Box::new(law))
            }
        })
    }

    /// [`Config::build_with`] for a run whose calls cover `call_len` frames,
    /// in `segments` calls a play: a law that holds state between calls
    /// (`followed`, `tempered`) first refuses a setup it could not hold. An
    /// empty coherence is none.
    pub fn build_for_calls(
        &self,
        model: &Model,
        ctx: &Context,
        coherence: &[f64],
        coherence_floor: Option<f64>,
        call_len: usize,
        segments: usize,
    ) -> Result<BuiltLaw, Refusal> {
        if let Config::Followed(_) = self {
            math::followed::check_hold(
                model.controls,
                model.drives,
                model.lines,
                model.df_hz,
                ctx.fs_hz,
                ctx.band_hz,
                call_len,
                segments,
            )?;
        }
        if let Config::Tempered(_) = self {
            math::tempered::check_hold(
                model.drives,
                model.lines,
                ctx.fs_hz,
                ctx.band_hz,
                call_len,
                segments,
            )?;
        }
        let coherence = Some(coherence).filter(|c| !c.is_empty());
        self.build_with(model, ctx, coherence, coherence_floor)
    }
}

/// A built-in law built for a run.
#[derive(Debug, Clone)]
pub enum BuiltLaw {
    /// `matrix`.
    Matrix(Box<MatrixLaw>),
    /// `gradient`.
    Gradient(Box<GradientLaw>),
    /// `paired`.
    Paired(Box<PairedLaw>),
    /// `followed`: its model moves, so it is called through
    /// [`BuiltLaw::seed_call`] and [`BuiltLaw::iterate_call`].
    Followed(Box<FollowedLaw>),
    /// `tempered`: its rule is kept between plays, so it is called through
    /// [`BuiltLaw::seed_call`] and [`BuiltLaw::iterate_call`].
    Tempered(Box<TemperedLaw>),
}

/// The refusal of a law that keeps state between plays when it is called
/// without its span and rung.
fn needs_span(id: &str) -> Refusal {
    Refusal::Segment(format!(
        "{id} keeps its state between plays and is called with the segment and the rung"
    ))
}

impl BuiltLaw {
    fn law(&self) -> Option<&dyn RecordLaw> {
        match self {
            BuiltLaw::Matrix(l) => Some(l.as_ref()),
            BuiltLaw::Gradient(l) => Some(l.as_ref()),
            BuiltLaw::Paired(l) => Some(l.as_ref()),
            BuiltLaw::Followed(_) | BuiltLaw::Tempered(_) => None,
        }
    }

    /// The id of a law that is called only with its span and rung.
    fn stateful_id(&self) -> &'static str {
        match self {
            BuiltLaw::Tempered(_) => TEMPERED.id,
            _ => FOLLOWED.id,
        }
    }

    /// The first drive over the call's span (segment `span.index` of
    /// `span.count`).
    pub fn seed_call(&mut self, reference: &[f64], span: Span) -> Result<Outputs, Refusal> {
        match self {
            BuiltLaw::Followed(l) => l.seed(reference, span).map(Outputs::from_step_with_dropped),
            BuiltLaw::Tempered(l) => l.seed(reference, span).map(Outputs::from_step_with_dropped),
            other => other.seed(reference).map(Outputs::from_step_with_dropped),
        }
    }

    /// The next drive from the play at `rung_db` over the call's span. A law
    /// that moves its model reports, on the call that moved it, how many grid
    /// lines each estimate moved.
    pub fn iterate_call(
        &mut self,
        reference: &[f64],
        response: &[f64],
        drive: &[f64],
        rung_db: f64,
        span: Span,
    ) -> Result<Outputs, Refusal> {
        match self {
            BuiltLaw::Followed(l) => l
                .iterate(reference, response, drive, rung_db, span)
                .map(|o| with_update(Outputs::from_step_with_dropped(o.step), o.update)),
            BuiltLaw::Tempered(l) => l
                .iterate(reference, response, drive, rung_db, span)
                .map(with_rule),
            other => other
                .iterate(reference, response, drive)
                .map(Outputs::from_step_with_dropped),
        }
    }
}

/// The model's update as `followed`'s values, when the model moved.
fn with_update(out: Outputs, u: ModelUpdate) -> Outputs {
    if !u.moved {
        return out;
    }
    out.with_value(ONE_PLAY_LINES, u.one_play_lines as f64)
        .with_value(TWO_PLAY_LINES, u.two_play_lines as f64)
}

/// `tempered`'s step with what its rule did as its values.
fn with_rule(o: TemperedStep) -> Outputs {
    Outputs::from_step_with_dropped(o.step)
        .with_value(STEP_BACK_BANDS, o.rule.step_back_bands as f64)
        .with_value(MEAN_GAIN, o.rule.mean_gain)
}

/// The fixed-model laws' one interface. `followed` and `tempered` are
/// refused here: they keep state between plays, and this interface carries
/// neither the segment nor the rung.
impl RecordLaw for BuiltLaw {
    fn id(&self) -> &'static str {
        match self.law() {
            Some(l) => l.id(),
            None => self.stateful_id(),
        }
    }

    fn controls(&self) -> usize {
        match self {
            BuiltLaw::Followed(l) => l.controls(),
            BuiltLaw::Tempered(l) => l.controls(),
            _ => self.law().map(|l| l.controls()).unwrap_or(0),
        }
    }

    fn drives(&self) -> usize {
        match self {
            BuiltLaw::Followed(l) => l.drives(),
            BuiltLaw::Tempered(l) => l.drives(),
            _ => self.law().map(|l| l.drives()).unwrap_or(0),
        }
    }

    fn seed(&self, reference: &[f64]) -> Result<Step, Refusal> {
        self.law()
            .ok_or_else(|| needs_span(self.stateful_id()))?
            .seed(reference)
    }

    fn iterate(&self, reference: &[f64], response: &[f64], drive: &[f64]) -> Result<Step, Refusal> {
        self.law()
            .ok_or_else(|| needs_span(self.stateful_id()))?
            .iterate(reference, response, drive)
    }
}

/// A built-in law behind the SDK's plain types: what each built-in law file
/// is. It works on whatever span a call carries, so it serves a whole record
/// and each of its segments alike.
#[derive(Debug, Clone)]
pub struct BuiltinFile {
    law: BuiltLaw,
    segments: usize,
}

impl BuiltinFile {
    /// Build the built-in law `decl` for `setup` with checked `params`.
    pub fn new(decl: &LawDecl, setup: &Setup, params: &Params) -> Result<Self, String> {
        let segments = setup.segment_count();
        let law = config(decl.id, params)?
            .build_for_calls(
                &setup.model,
                &setup.context(),
                &setup.coherence,
                setup.coherence_floor,
                setup.call_len(),
                segments,
            )
            .map_err(|r| format!("{}: {r}", r.name()))?;
        Ok(BuiltinFile { law, segments })
    }

    /// The law built.
    pub fn law(&self) -> &BuiltLaw {
        &self.law
    }

    /// The first drive.
    pub fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        let span = self.span(inputs);
        self.law
            .seed_call(&inputs.reference, span)
            .map_err(|r| format!("{}: {r}", r.name()))
    }

    fn span(&self, inputs: &Inputs) -> Span {
        Span {
            index: inputs.segment_index,
            count: self.segments,
        }
    }

    /// Every drive after it.
    pub fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        if inputs.kind == PlayKind::Seed {
            return self.seed(inputs);
        }
        let span = self.span(inputs);
        self.law
            .iterate_call(
                &inputs.reference,
                &inputs.response,
                &inputs.drive_in_force,
                inputs.rung_db,
                span,
            )
            .map_err(|r| format!("{}: {r}", r.name()))
    }
}

#[cfg(test)]
mod tests {
    use super::super::manifest_shapes;
    use super::*;

    #[test]
    fn mimo_twr_each_declaration_reads_every_parameter_at_its_default() {
        for d in &ALL {
            let m = d.manifest();
            assert_eq!(m.law.name, d.id);
            assert_eq!(manifest_shapes(&m), d.shapes, "{}", d.id);
            assert!(m.law.diagnostics.len() <= super::super::MAX_VALUES);
            let c = config(d.id, &defaults(d)).unwrap();
            assert_eq!(c.decl().id, d.id);
        }
        assert_eq!(ALL[0].id, "matrix");
        assert!(config("inverse", &Params(Vec::new())).is_err());
        assert!(!manifest_shapes(&PAIRED.manifest()).contains(&Shape::Wide));
    }

    #[test]
    fn mimo_twr_the_declared_defaults_are_the_owners_for_matrix_and_the_law_maths_otherwise() {
        // `matrix` declares the owner's gain and floor (2026-11-29) and
        // growth limits (2026-11-30), the law math's defaults otherwise.
        match config("matrix", &defaults(&MATRIX)).unwrap() {
            Config::Matrix(p) => assert_eq!(
                p,
                MatrixParams {
                    gain: 0.25,
                    regularization: Regularization::Tikhonov { floor: 0.01 },
                    limits: MATRIX_GROWTH_LIMITS,
                    ..MatrixParams::default()
                }
            ),
            c => panic!("{c:?}"),
        }
        match config("gradient", &defaults(&GRADIENT)).unwrap() {
            Config::Gradient(p) => assert_eq!(p, GradientParams::default()),
            c => panic!("{c:?}"),
        }
        match config("paired", &defaults(&PAIRED)).unwrap() {
            Config::Paired(p) => {
                assert_eq!(p.params(3, 3), PairedParams::with_pairing(vec![0, 1, 2]))
            }
            c => panic!("{c:?}"),
        }
        // `followed` declares the law math's defaults, with `matrix`'s
        // growth limits.
        match config("followed", &defaults(&FOLLOWED)).unwrap() {
            Config::Followed(p) => assert_eq!(
                p,
                FollowedParams {
                    limits: MATRIX_GROWTH_LIMITS,
                    ..FollowedParams::default()
                }
            ),
            c => panic!("{c:?}"),
        }
        // `tempered` declares the law math's defaults, with `matrix`'s
        // growth limits.
        match config("tempered", &defaults(&TEMPERED)).unwrap() {
            Config::Tempered(p) => assert_eq!(
                p,
                TemperedParams {
                    limits: MATRIX_GROWTH_LIMITS,
                    ..TemperedParams::default()
                }
            ),
            c => panic!("{c:?}"),
        }
    }

    /// `followed`'s one-play estimate uses no control's row under the
    /// setup's coherence floor: the floor given reaches the law, 0.8 where
    /// none is, and one that is not a number from 0 up to under 1 is refused
    /// by name.
    #[test]
    fn mimo_twr_followed_takes_the_setup_s_coherence_floor() {
        let (model, ctx) = small();
        let c = config("followed", &defaults(&FOLLOWED)).unwrap();
        let floor_of = |f: Option<f64>| match c.build_for_calls(&model, &ctx, &[], f, 256, 1) {
            Ok(BuiltLaw::Followed(l)) => Ok(l.trust_floor()),
            Ok(other) => panic!("{other:?}"),
            Err(e) => Err(e.name()),
        };
        assert_eq!(floor_of(None), Ok(0.8));
        assert_eq!(floor_of(Some(0.8)), Ok(0.8));
        assert_eq!(floor_of(Some(0.6)), Ok(0.6));
        for bad in [f64::NAN, -0.1, 1.0, 1.5] {
            assert_eq!(floor_of(Some(bad)), Err("model"), "{bad}");
        }
        // The fixed-model laws ignore it.
        let m = config("matrix", &defaults(&MATRIX)).unwrap();
        assert!(m
            .build_for_calls(&model, &ctx, &[], Some(0.6), 256, 1)
            .is_ok());
    }

    fn small() -> (Model, Context) {
        let model = Model {
            df_hz: 8.0,
            lines: 33,
            controls: 2,
            drives: 2,
            response: (0..33 * 4)
                .map(|i| {
                    super::super::C64::new(if i % 4 == 0 || i % 4 == 3 { 1.0 } else { 0.1 }, 0.0)
                })
                .collect(),
            trusted: vec![true; 66],
        };
        let ctx = Context {
            fs_hz: 512.0,
            band_hz: (20.0, 200.0),
            weights: vec![1.0; 2],
        };
        (model, ctx)
    }

    #[test]
    fn mimo_twr_followed_is_refused_without_its_span_and_rung() {
        let (model, ctx) = small();
        let mut law = config("followed", &defaults(&FOLLOWED))
            .unwrap()
            .build(&model, &ctx)
            .unwrap();
        let r: Vec<f64> = (0..2 * 256).map(|k| (0.3 * k as f64).sin() * 0.5).collect();
        let refused = law.seed(&r).unwrap_err();
        assert_eq!(refused.name(), "segment");
        assert_eq!(RecordLaw::id(&law), "followed");
        let d = law.seed_call(&r, Span::WHOLE).unwrap().drive;
        let out = law.iterate_call(&r, &r, &d, -6.0, Span::WHOLE).unwrap();
        let keys: Vec<&str> = out.values.iter().map(|(k, _)| k.as_str()).collect();
        assert_eq!(
            keys,
            FOLLOWED.value_keys(),
            "every value on a call that moves the model"
        );
    }

    /// Each built-in declares `dropped_lines`, the record lines in the band
    /// with a trusted control that it left uncorrected because their matrix
    /// gives no inverse, and reports it on every call, so the operator sees
    /// it in the play's law values and the run record.
    #[test]
    fn mimo_twr_each_built_in_declares_and_reports_its_dropped_lines() {
        for d in &ALL {
            let m = d.manifest();
            let v = m.law.diagnostics.iter().find(|v| v.key == "dropped_lines");
            assert_eq!(
                v.map(|v| v.label.as_str()),
                Some("Lines dropped"),
                "{}",
                d.id
            );
        }
        let step = Step {
            drive: vec![0.0; 4],
            corrected_lines: 31,
            clamped_lines: 0,
            dropped_lines: 5,
            peak_scale: vec![1.0],
        };
        let out = Outputs::from_step_with_dropped(step.clone());
        assert!(out.values.contains(&("dropped_lines".to_string(), 5.0)));
        let none = Outputs::from_step_with_dropped(Step {
            dropped_lines: 0,
            ..step.clone()
        });
        assert!(none.values.contains(&("dropped_lines".to_string(), 0.0)));
        // The three-count form is unchanged, for a law that declares only
        // those three.
        let old = Outputs::from_step(step);
        assert_eq!(
            old.values
                .iter()
                .map(|(k, _)| k.as_str())
                .collect::<Vec<_>>(),
            ["corrected_lines", "clamped_lines", "peak_scale"]
        );
    }

    /// The owner's ruling of 2026-11-30: `matrix`'s growth limits default to
    /// the values the tuning study and the screen ran with, 120 dB a line,
    /// 120 dB a peak and a 40 dB floor, and are accepted by the law math;
    /// `followed` and `tempered` declare the same; `gradient` and `paired`
    /// keep 6, 6 and 40.
    #[test]
    fn mimo_twr_matrix_declares_the_owners_growth_limits_and_the_others_keep_theirs() {
        let at = |d: &LawDecl| match config(d.id, &defaults(d)).unwrap() {
            Config::Matrix(p) => p.limits,
            Config::Gradient(p) => p.limits,
            Config::Paired(p) => p.limits,
            Config::Followed(p) => p.limits,
            Config::Tempered(p) => p.limits,
        };
        let m = at(&MATRIX);
        assert_eq!(
            (m.max_db_per_play, m.max_peak_db_per_play, m.floor_db),
            (120.0, 120.0, 40.0)
        );
        assert!(m.check().is_ok());
        assert_eq!(at(&FOLLOWED), m, "followed");
        assert_eq!(at(&TEMPERED), m, "tempered");
        for d in [&GRADIENT, &PAIRED] {
            assert_eq!(at(d), GrowthLimits::default(), "{}", d.id);
        }
        let math = GrowthLimits::default();
        assert_eq!(
            (
                math.max_db_per_play,
                math.max_peak_db_per_play,
                math.floor_db
            ),
            (6.0, 6.0, 40.0)
        );
    }

    #[test]
    fn mimo_twr_tempered_is_refused_without_its_span_and_rung_and_reads_the_coherence() {
        let (model, ctx) = small();
        let c = config("tempered", &defaults(&TEMPERED)).unwrap();
        let mut law = c.build(&model, &ctx).unwrap();
        let r: Vec<f64> = (0..2 * 256).map(|k| (0.3 * k as f64).sin() * 0.5).collect();
        assert_eq!(law.seed(&r).unwrap_err().name(), "segment");
        assert_eq!(RecordLaw::id(&law), "tempered");
        let d = law.seed_call(&r, Span::WHOLE).unwrap().drive;
        let out = law.iterate_call(&r, &r, &d, -6.0, Span::WHOLE).unwrap();
        let keys: Vec<&str> = out.values.iter().map(|(k, _)| k.as_str()).collect();
        assert_eq!(keys, TEMPERED.value_keys(), "every value on every play");
        // A coherence of the wrong size is refused; an empty one is none.
        let e = c
            .build_for_calls(&model, &ctx, &[0.9; 3], None, 256, 1)
            .unwrap_err();
        assert_eq!(e.name(), "model");
        assert!(c.build_for_calls(&model, &ctx, &[], None, 256, 1).is_ok());
        // At the trust floor everywhere, no line is stepped: the default
        // floor when the setup states none, and the setup's when it does.
        for floor in [None, Some(0.8)] {
            let mut held = c
                .build_for_calls(&model, &ctx, &[0.8; 66], floor, 256, 1)
                .unwrap();
            let d = held.seed_call(&r, Span::WHOLE).unwrap().drive;
            let y: Vec<f64> = d.iter().map(|v| 0.5 * v).collect();
            let out = held.iterate_call(&r, &y, &d, -6.0, Span::WHOLE).unwrap();
            assert_eq!(out.values[5], (MEAN_GAIN.to_string(), 0.0), "{floor:?}");
        }
        // The setup's floor reaches the law: at 0.7 the same lines get
        // 0.25 x (0.8 - 0.7) / (0.95 - 0.7) = 0.1.
        let mut lower = c
            .build_for_calls(&model, &ctx, &[0.8; 66], Some(0.7), 256, 1)
            .unwrap();
        let d = lower.seed_call(&r, Span::WHOLE).unwrap().drive;
        let y: Vec<f64> = d.iter().map(|v| 0.5 * v).collect();
        let out = lower.iterate_call(&r, &y, &d, -6.0, Span::WHOLE).unwrap();
        assert_eq!(out.values[5].0, MEAN_GAIN);
        assert!((out.values[5].1 - 0.1).abs() < 1e-12, "{:?}", out.values[5]);
        // A floor at or over margin_full is refused by name.
        let e = c
            .build_for_calls(&model, &ctx, &[0.8; 66], Some(0.95), 256, 1)
            .unwrap_err();
        assert_eq!(e.name(), "model");
        let mut held = c
            .build_for_calls(&model, &ctx, &[0.8; 66], None, 256, 1)
            .unwrap();
        let d = held.seed_call(&r, Span::WHOLE).unwrap().drive;
        let y: Vec<f64> = d.iter().map(|v| 0.5 * v).collect();
        let out = held.iterate_call(&r, &y, &d, -6.0, Span::WHOLE).unwrap();
        assert_eq!(out.values[5], (MEAN_GAIN.to_string(), 0.0));
        let moved = out
            .drive
            .iter()
            .zip(&d)
            .fold(0.0f64, |m, (a, b)| m.max((a - b).abs()));
        assert!(moved < 1e-12, "{moved:e}");
    }

    #[test]
    fn mimo_twr_matrix_s_floor_is_relative_to_the_band_or_to_each_line() {
        use crate::ParamValue;
        match config("matrix", &defaults(&MATRIX)).unwrap() {
            Config::Matrix(p) => {
                assert_eq!(p.regularization, Regularization::Tikhonov { floor: 0.01 })
            }
            c => panic!("{c:?}"),
        }
        let mut p = defaults(&MATRIX);
        for x in p.0.iter_mut() {
            if x.key == "floor_relative_to" {
                x.value = ParamValue::Choice("line".into());
            }
        }
        match config("matrix", &p).unwrap() {
            Config::Matrix(p) => assert_eq!(
                p.regularization,
                Regularization::TikhonovLine { floor: 0.01 }
            ),
            c => panic!("{c:?}"),
        }
    }

    #[test]
    fn mimo_twr_each_option_reaches_the_mathematics() {
        use crate::ParamValue;
        let set = |d: &LawDecl, key: &str, v: ParamValue| {
            let mut p = defaults(d);
            for x in p.0.iter_mut() {
                if x.key == key {
                    x.value = v.clone();
                }
            }
            p
        };
        match config(
            "matrix",
            &set(
                &MATRIX,
                "regularization",
                ParamValue::Choice("truncate".into()),
            ),
        )
        .unwrap()
        {
            Config::Matrix(p) => assert_eq!(
                p.regularization,
                Regularization::Truncate {
                    condition_limit: DEFAULT_CONDITION_LIMIT
                }
            ),
            c => panic!("{c:?}"),
        }
        match config(
            "paired",
            &set(&PAIRED, "pairing", ParamValue::Choice("spread".into())),
        )
        .unwrap()
        {
            Config::Paired(p) => assert_eq!(p.params(6, 3).pairing, vec![0, 2, 4]),
            c => panic!("{c:?}"),
        }
        match config(
            "gradient",
            &set(&GRADIENT, GROWTH_FLOOR_KEY, ParamValue::Number(60.0)),
        )
        .unwrap()
        {
            Config::Gradient(p) => assert_eq!(p.limits.floor_db, 60.0),
            c => panic!("{c:?}"),
        }
    }
}
