//! The declarations of the built-in MIMO TWR laws (`matrix`, `gradient`,
//! `paired`): their names, parameters, values, shapes, whether they change
//! their model, the longest record and whether they accept a segmented call,
//! as plain data, and the one constructor ([`config`], [`Config::build`])
//! that the law files and the controller's native laws both call, so a
//! parameter means the same mathematics on either side. A law of your own
//! does not need this module.
//!
//! Every default here is the law math's own: the gain, the Tikhonov floor,
//! the start scale and the growth clamps are [`MatrixParams::default`],
//! [`GradientParams::default`] and [`PairedParams::with_pairing`]. Two knobs
//! have no default in the law math and are set here: the condition limit
//! used when truncation is chosen (1000) and the pairing of `paired`
//! (`spread`, the pairing the law math's own parity vectors use; on a square
//! setup it is drive j with control j).

use super::{
    math, Context, GrowthLimits, Inputs, ManifestBuilder, MimoTwrManifest, Model, Outputs,
    PlayKind, RecordLaw, Refusal, Regularization, Setup, Shape, Step, ALL_SHAPES, CLAMPED_LINES,
    CORRECTED_LINES, DROPPED_LINES, MAX_RECORD_LEN, PEAK_SCALE,
};
use crate::Params;
use math::gradient::{GradientLaw, GradientParams};
use math::matrix::{MatrixLaw, MatrixParams};
use math::paired::{PairedLaw, PairedParams};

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
/// still bound every play. `gradient` and `paired` keep the law math's 6, 6
/// and 40.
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

/// Every built-in law, the default (`matrix`) first.
pub const ALL: [LawDecl; 3] = [MATRIX, GRADIENT, PAIRED];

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
        }
    }

    /// Build the law for a model and context. A refusal is named.
    pub fn build(&self, model: &Model, ctx: &Context) -> Result<BuiltLaw, Refusal> {
        Ok(match self {
            Config::Matrix(p) => BuiltLaw::Matrix(Box::new(MatrixLaw::new(model, ctx, *p)?)),
            Config::Gradient(p) => BuiltLaw::Gradient(Box::new(GradientLaw::new(model, ctx, *p)?)),
            Config::Paired(p) => BuiltLaw::Paired(Box::new(PairedLaw::new(
                model,
                ctx,
                p.params(model.controls, model.drives),
            )?)),
        })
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
}

impl BuiltLaw {
    fn law(&self) -> &dyn RecordLaw {
        match self {
            BuiltLaw::Matrix(l) => l.as_ref(),
            BuiltLaw::Gradient(l) => l.as_ref(),
            BuiltLaw::Paired(l) => l.as_ref(),
        }
    }
}

impl RecordLaw for BuiltLaw {
    fn id(&self) -> &'static str {
        self.law().id()
    }

    fn controls(&self) -> usize {
        self.law().controls()
    }

    fn drives(&self) -> usize {
        self.law().drives()
    }

    fn seed(&self, reference: &[f64]) -> Result<Step, Refusal> {
        self.law().seed(reference)
    }

    fn iterate(&self, reference: &[f64], response: &[f64], drive: &[f64]) -> Result<Step, Refusal> {
        self.law().iterate(reference, response, drive)
    }
}

/// A built-in law behind the SDK's plain types: what each built-in law file
/// is. It works on whatever span a call carries, so it serves a whole record
/// and each of its segments alike.
#[derive(Debug, Clone)]
pub struct BuiltinFile {
    law: BuiltLaw,
}

impl BuiltinFile {
    /// Build the built-in law `decl` for `setup` with checked `params`.
    pub fn new(decl: &LawDecl, setup: &Setup, params: &Params) -> Result<Self, String> {
        let law = config(decl.id, params)?
            .build(&setup.model, &setup.context())
            .map_err(|r| format!("{}: {r}", r.name()))?;
        Ok(BuiltinFile { law })
    }

    /// The law built.
    pub fn law(&self) -> &BuiltLaw {
        &self.law
    }

    /// The first drive.
    pub fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        self.law
            .seed(&inputs.reference)
            .map(Outputs::from_step_with_dropped)
            .map_err(|r| format!("{}: {r}", r.name()))
    }

    /// Every drive after it.
    pub fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
        if inputs.kind == PlayKind::Seed {
            return self.seed(inputs);
        }
        self.law
            .iterate(&inputs.reference, &inputs.response, &inputs.drive_in_force)
            .map(Outputs::from_step_with_dropped)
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
    /// `gradient` and `paired` keep 6, 6 and 40.
    #[test]
    fn mimo_twr_matrix_declares_the_owners_growth_limits_and_the_others_keep_theirs() {
        let at = |d: &LawDecl| match config(d.id, &defaults(d)).unwrap() {
            Config::Matrix(p) => p.limits,
            Config::Gradient(p) => p.limits,
            Config::Paired(p) => p.limits,
        };
        let m = at(&MATRIX);
        assert_eq!(
            (m.max_db_per_play, m.max_peak_db_per_play, m.floor_db),
            (120.0, 120.0, 40.0)
        );
        assert!(m.check().is_ok());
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
