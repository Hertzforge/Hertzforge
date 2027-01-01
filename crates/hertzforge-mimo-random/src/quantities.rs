//! The display quantities of design 9.6, served in process.
//!
//! [`MimoRandomService::quantity`] answers one [`MimoQuantity`] with a
//! [`Series`]: one or more traces on the band's lines, each line with its bin
//! edges so a plot can draw it as steps. Nothing here decimates or encodes: the
//! wire adapter subscribes by quantity and index, calls this, and decimates to the
//! plot's width. A quantity that does not exist yet (before identification, before
//! the first judged loop) or an index out of range is `None`.
//!
//! Levels: `psd`, `ref`, `drive_psd`, `trace` and the cross spectra are at the
//! level the run is at (the reference and its tolerance lines scaled to it), so
//! the measured trace sits on the reference when the loop is converged.
//! `error_db` and the prediction are referred to full level.

use crate::guards::DriveFactors;
use crate::report::Prediction;
use crate::service::MimoRandomService;
use hertzforge_sdm::law::{DiagnosticData, DiagnosticValue, Tolerances};
use hertzforge_sdm::{HermitianStack, MatrixStack};
use serde::{Deserialize, Serialize};

/// A quantity a screen can subscribe to, by name and index.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum MimoQuantity {
    /// Control `i`'s PSD (control space).
    Psd(usize),
    /// The reference PSD of control `i` with its alarm and abort lines.
    Ref(usize),
    /// Control `i`'s noise floor, measured with the drives off; answered until the
    /// first loop is judged.
    Noise(usize),
    /// Coherence between controls `i` and `j`.
    Coh(usize, usize),
    /// Phase between controls `i` and `j`, degrees.
    Phase(usize, usize),
    /// Magnitude of the cross spectrum between controls `i` and `j`.
    CsdMag(usize, usize),
    /// Every control's error against the reference per line, dB, full level.
    ErrorDb,
    /// Every control's coherence error per line: the rms over its partners `j` of
    /// the measured squared coherence with `j` minus the reference's (the error
    /// heatmap's second mode, design 9.3). Zero on a test with one control.
    CohError,
    /// Drive `k`'s PSD (physical).
    DrivePsd(usize),
    /// Coherence between drives `k` and `l`.
    DriveCoh(usize, usize),
    /// The FRF the law sees, control `i` by law drive `k`: magnitude and phase.
    Frf(usize, usize),
    /// The FRF's singular values per line.
    Sv,
    /// The FRF's condition number per line.
    Cond,
    /// Control `i`'s multiple coherence (identification).
    Mcoh(usize),
    /// The change cap applied to drive `k` per line, dB (0 where it did not bind).
    Cap(usize),
    /// Each control-space DOF's rms over the band, against the reference's.
    DofRms,
    /// The sum of the control PSDs against the sum of the reference PSDs.
    Trace,
    /// The predicted rms of drive `k` against its ceiling.
    PredDriveRms(usize),
    /// The predicted error of control `i` per line, dB.
    PredErrorDb(usize),
    /// A law diagnostic by its declared key; `index` picks a control or a drive
    /// for the per-control and per-drive layouts.
    LawDiagnostic { key: String, index: Option<usize> },
    /// The spread of the controls' errors on what the envelope abort judges (each
    /// line, or each band of `protections.envelope_bands`): per group, the lowest,
    /// median and highest control error, dB, with the tightest control's alarm and
    /// abort lines in dB, widened as the envelope widens them during the soft start.
    /// Each control is judged against its own abort lines: `over own abort` and
    /// `under own abort` are 1 where some control is past its own, and `limits
    /// differ` is 1 where the controls' lines are not all the same.
    ErrorSpread,
    /// Each judged loop's share of the envelope outside its lines, over the run
    /// ([`ToleranceLoop`]), percent against run time.
    OutOfTolerance,
}

/// One judged loop's envelope, as a share of what it judged: the run time it ended
/// at, the percent of all controls' judged lines (or bands) outside the alarm lines
/// and outside the abort lines, and for the control nearest its abort the percent
/// outside its abort lines and the percent at which its abort trips.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ToleranceLoop {
    pub time_s: f64,
    pub outside_alarm_pct: f64,
    pub outside_abort_pct: f64,
    pub worst_outside_abort_pct: f64,
    pub trip_pct: f64,
}

/// One trace.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Trace {
    pub label: String,
    pub y: Vec<f64>,
}

/// A quantity's answer: traces over `x`. For a quantity on the line grid `x` is
/// each band line's frequency and `edges` (one more than `x`) the bin edges for
/// stepped drawing; for a quantity over channels `x` is the index and `edges` is
/// empty.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Series {
    pub name: String,
    /// The unit of `y`.
    pub unit: String,
    pub x: Vec<f64>,
    pub edges: Vec<f64>,
    pub traces: Vec<Trace>,
}

/// What the quantities read from the service.
pub(crate) struct View<'a> {
    pub lines: usize,
    pub df_hz: f64,
    pub band: (usize, usize),
    pub n_r: usize,
    pub n_d: usize,
    pub level_db: f64,
    pub reference: &'a HermitianStack,
    pub tolerances: &'a Tolerances,
    pub response_full: Option<&'a HermitianStack>,
    /// Each control's PSD under the identification drive (line-major), drawn as
    /// the control's PSD until the first loop is judged.
    pub live_response: &'a [f64],
    /// Each control's noise floor (line-major), empty until it is measured.
    pub noise: &'a [f64],
    pub error_lines: &'a [f64],
    pub limit_holds: &'a [Option<(usize, f64)>],
    pub drive_full: &'a HermitianStack,
    pub frf: Option<&'a MatrixStack>,
    pub coherence: &'a [f64],
    pub condition: &'a [f64],
    pub caps: Option<&'a DriveFactors>,
    pub prediction: Option<&'a Prediction>,
    pub diagnostics: &'a [DiagnosticValue],
    /// What the envelope judges at once: each line, or each band.
    pub envelope_groups: &'a [(usize, usize)],
    /// How far the envelope's lines are widened now, dB (the soft start's).
    pub envelope_relax_db: f64,
    pub tolerance: &'a [ToleranceLoop],
}

/// An owned copy of what the quantities read, taken after a loop so a display can
/// be answered from another thread while the run computes the next loop.
#[derive(Debug, Clone)]
pub struct QuantitySnapshot {
    pub(crate) lines: usize,
    pub(crate) df_hz: f64,
    pub(crate) band: (usize, usize),
    pub(crate) n_r: usize,
    pub(crate) n_d: usize,
    pub(crate) level_db: f64,
    pub(crate) reference: std::sync::Arc<HermitianStack>,
    pub(crate) tolerances: std::sync::Arc<Tolerances>,
    pub(crate) achievable: Option<std::sync::Arc<HermitianStack>>,
    pub(crate) response_full: Option<HermitianStack>,
    pub(crate) live_response: Vec<f64>,
    pub(crate) noise: Vec<f64>,
    pub(crate) error_lines: Vec<f64>,
    pub(crate) limit_holds: Vec<Option<(usize, f64)>>,
    pub(crate) drive_full: HermitianStack,
    pub(crate) frf: Option<MatrixStack>,
    pub(crate) coherence: Vec<f64>,
    pub(crate) condition: Vec<f64>,
    pub(crate) caps: Option<DriveFactors>,
    pub(crate) prediction: Option<Prediction>,
    pub(crate) diagnostics: Vec<DiagnosticValue>,
    pub(crate) envelope_groups: std::sync::Arc<Vec<(usize, usize)>>,
    pub(crate) envelope_relax_db: f64,
    pub(crate) tolerance: Vec<ToleranceLoop>,
}

impl QuantitySnapshot {
    fn view(&self) -> View<'_> {
        View {
            lines: self.lines,
            df_hz: self.df_hz,
            band: self.band,
            n_r: self.n_r,
            n_d: self.n_d,
            level_db: self.level_db,
            reference: &self.reference,
            tolerances: &self.tolerances,
            response_full: self.response_full.as_ref(),
            live_response: &self.live_response,
            noise: &self.noise,
            error_lines: &self.error_lines,
            limit_holds: &self.limit_holds,
            drive_full: &self.drive_full,
            frf: self.frf.as_ref(),
            coherence: &self.coherence,
            condition: &self.condition,
            caps: self.caps.as_ref(),
            prediction: self.prediction.as_ref(),
            diagnostics: &self.diagnostics,
            envelope_groups: &self.envelope_groups,
            envelope_relax_db: self.envelope_relax_db,
            tolerance: &self.tolerance,
        }
    }

    /// The quantity `q`, exactly as [`MimoRandomService::quantity`] answered it
    /// when the snapshot was taken.
    pub fn quantity(&self, q: &MimoQuantity) -> Option<Series> {
        self.view().quantity(q)
    }

    /// The control-space response at full level, once a loop has been judged.
    pub fn response_full(&self) -> Option<&HermitianStack> {
        self.response_full.as_ref()
    }

    /// The reference at full level, in the control space.
    pub fn reference(&self) -> &HermitianStack {
        &self.reference
    }

    /// The achievable reference `P G_ref P^H` at full level, in the control space
    /// ([`MimoRandomService::achievable_reference`]).
    pub fn achievable(&self) -> Option<&HermitianStack> {
        self.achievable.as_deref()
    }

    /// The level the run was at, dB (not finite before the loop engages).
    pub fn level_db(&self) -> f64 {
        self.level_db
    }

    /// On each line of the band, the limit that held the drive down while the last judged loop
    /// played and its measured level over its ceiling, dB: a limit channel by its place in the
    /// configuration, a virtual limit by its place after them.
    pub fn limit_holds(&self) -> Vec<Option<(usize, f64)>> {
        (self.band.0..self.band.1)
            .map(|line| self.limit_holds.get(line).copied().flatten())
            .collect()
    }

    /// The controlled band, half-open, in lines.
    pub fn band(&self) -> (usize, usize) {
        self.band
    }

    /// Line spacing, Hz.
    pub fn df_hz(&self) -> f64 {
        self.df_hz
    }
}

impl View<'_> {
    fn grid(&self, name: &str, unit: &str, traces: Vec<Trace>) -> Series {
        let (lo, hi) = self.band;
        Series {
            name: name.into(),
            unit: unit.into(),
            x: (lo..hi).map(|k| k as f64 * self.df_hz).collect(),
            edges: (lo..=hi).map(|k| (k as f64 - 0.5) * self.df_hz).collect(),
            traces,
        }
    }

    fn band_of(&self, f: impl Fn(usize) -> f64) -> Vec<f64> {
        (self.band.0..self.band.1).map(f).collect()
    }

    fn level(&self) -> f64 {
        if self.level_db.is_finite() {
            10f64.powf(self.level_db / 10.0)
        } else {
            1.0
        }
    }
}

fn db(x: f64) -> f64 {
    if x > 0.0 {
        10.0 * x.log10()
    } else {
        f64::NAN
    }
}

/// Control `i`'s coherence error on `line`: the rms over every other control `j`
/// of `gamma^2_measured(i, j) - gamma^2_reference(i, j)`; 0 with no partner.
fn coherence_error(m: &HermitianStack, r: &HermitianStack, line: usize, i: usize) -> f64 {
    let n = m.n();
    if n < 2 {
        return 0.0;
    }
    let s: f64 = (0..n)
        .filter(|&j| j != i)
        .map(|j| {
            let e = coherence(m, line, i, j) - coherence(r, line, i, j);
            e * e
        })
        .sum();
    (s / (n - 1) as f64).sqrt()
}

fn coherence(g: &HermitianStack, line: usize, i: usize, j: usize) -> f64 {
    let d = g.get(line, i, i).re * g.get(line, j, j).re;
    if d > 0.0 {
        (g.get(line, i, j).norm_sqr() / d).min(1.0)
    } else {
        0.0
    }
}

impl MimoRandomService {
    /// The quantity `q`, or `None` when it does not exist yet or the index is out
    /// of range.
    pub fn quantity(&self, q: &MimoQuantity) -> Option<Series> {
        self.quantity_state().quantity(q)
    }

    /// An owned copy of what the quantities read now (see [`QuantitySnapshot`]).
    pub fn quantity_snapshot(&self) -> QuantitySnapshot {
        let v = self.quantity_state();
        QuantitySnapshot {
            lines: v.lines,
            df_hz: v.df_hz,
            band: v.band,
            n_r: v.n_r,
            n_d: v.n_d,
            level_db: v.level_db,
            reference: self.reference_shared(),
            tolerances: self.tolerances_shared(),
            achievable: self.achievable_shared(),
            response_full: v.response_full.cloned(),
            // Read only until the first loop is judged.
            live_response: if v.response_full.is_none() {
                v.live_response.to_vec()
            } else {
                Vec::new()
            },
            noise: if v.response_full.is_none() {
                v.noise.to_vec()
            } else {
                Vec::new()
            },
            error_lines: v.error_lines.to_vec(),
            limit_holds: v.limit_holds.to_vec(),
            drive_full: v.drive_full.clone(),
            frf: v.frf.cloned(),
            coherence: v.coherence.to_vec(),
            condition: v.condition.to_vec(),
            caps: v.caps.cloned(),
            prediction: v.prediction.cloned(),
            diagnostics: v.diagnostics.to_vec(),
            envelope_groups: self.envelope_groups_shared(),
            envelope_relax_db: v.envelope_relax_db,
            tolerance: v.tolerance.to_vec(),
        }
    }
}

impl View<'_> {
    /// The quantity `q` of this view.
    fn quantity(&self, q: &MimoQuantity) -> Option<Series> {
        let v = self;
        let (n_r, n_d) = (v.n_r, v.n_d);
        let p = v.level();
        let t = |label: &str, y: Vec<f64>| Trace {
            label: label.into(),
            y,
        };
        match q {
            MimoQuantity::Psd(i) if *i < n_r => {
                // Before the first loop, the identification's response at the level
                // it played.
                let y = match v.response_full {
                    Some(r) => v.band_of(|l| r.get(l, *i, *i).re * p),
                    None if v.live_response.len() == v.lines * n_r => {
                        v.band_of(|l| v.live_response[l * n_r + *i])
                    }
                    None => return None,
                };
                Some(v.grid("psd", "units^2/Hz", vec![t("measured", y)]))
            }
            MimoQuantity::Noise(i) if *i < n_r => {
                if v.response_full.is_some() || v.noise.len() != v.lines * n_r {
                    return None;
                }
                Some(v.grid(
                    "noise",
                    "units^2/Hz",
                    vec![t("noise floor", v.band_of(|l| v.noise[l * n_r + *i]))],
                ))
            }
            MimoQuantity::Ref(i) if *i < n_r => {
                let k = |l: usize| l * n_r + *i;
                let tol = v.tolerances;
                Some(v.grid(
                    "ref",
                    "units^2/Hz",
                    vec![
                        t(
                            "reference",
                            v.band_of(|l| v.reference.get(l, *i, *i).re * p),
                        ),
                        t("alarm upper", v.band_of(|l| tol.alarm_upper[k(l)] * p)),
                        t("alarm lower", v.band_of(|l| tol.alarm_lower[k(l)] * p)),
                        t("abort upper", v.band_of(|l| tol.abort_upper[k(l)] * p)),
                        t("abort lower", v.band_of(|l| tol.abort_lower[k(l)] * p)),
                    ],
                ))
            }
            MimoQuantity::Coh(i, j) if *i < n_r && *j < n_r => {
                let r = v.response_full?;
                Some(v.grid(
                    "coh",
                    "",
                    vec![
                        t("measured", v.band_of(|l| coherence(r, l, *i, *j))),
                        t(
                            "reference",
                            v.band_of(|l| coherence(v.reference, l, *i, *j)),
                        ),
                    ],
                ))
            }
            MimoQuantity::Phase(i, j) if *i < n_r && *j < n_r => {
                let r = v.response_full?;
                Some(v.grid(
                    "phase",
                    "deg",
                    vec![
                        t(
                            "measured",
                            v.band_of(|l| r.get(l, *i, *j).arg().to_degrees()),
                        ),
                        t(
                            "reference",
                            v.band_of(|l| v.reference.get(l, *i, *j).arg().to_degrees()),
                        ),
                    ],
                ))
            }
            MimoQuantity::CsdMag(i, j) if *i < n_r && *j < n_r => {
                let r = v.response_full?;
                Some(v.grid(
                    "csd_mag",
                    "units^2/Hz",
                    vec![
                        t("measured", v.band_of(|l| r.get(l, *i, *j).norm() * p)),
                        t(
                            "reference",
                            v.band_of(|l| v.reference.get(l, *i, *j).norm() * p),
                        ),
                    ],
                ))
            }
            MimoQuantity::ErrorDb => {
                if v.error_lines.is_empty() {
                    return None;
                }
                Some(
                    v.grid(
                        "error_db",
                        "dB",
                        (0..n_r)
                            .map(|i| t(&format!("{i}"), v.band_of(|l| v.error_lines[l * n_r + i])))
                            .collect(),
                    ),
                )
            }
            MimoQuantity::CohError => {
                let r = v.response_full?;
                let rows = (0..n_r)
                    .map(|i| {
                        t(
                            &format!("{i}"),
                            v.band_of(|l| coherence_error(r, v.reference, l, i)),
                        )
                    })
                    .collect();
                Some(v.grid("coh_error", "", rows))
            }
            MimoQuantity::DrivePsd(k) if *k < n_d => Some(v.grid(
                "drive_psd",
                "V^2/Hz",
                vec![t(
                    "drive",
                    v.band_of(|l| v.drive_full.get(l, *k, *k).re * p),
                )],
            )),
            MimoQuantity::DriveCoh(k, m) if *k < n_d && *m < n_d => Some(v.grid(
                "drive_coh",
                "",
                vec![t(
                    "drive",
                    v.band_of(|l| coherence(v.drive_full, l, *k, *m)),
                )],
            )),
            MimoQuantity::Frf(i, k) => {
                let h = v.frf?;
                if *i >= h.rows() || *k >= h.cols() {
                    return None;
                }
                Some(v.grid(
                    "frf",
                    "units/V, deg",
                    vec![
                        t("magnitude", v.band_of(|l| h.get(l, *i, *k).norm())),
                        t("phase", v.band_of(|l| h.get(l, *i, *k).arg().to_degrees())),
                    ],
                ))
            }
            MimoQuantity::Sv => {
                let h = v.frf?;
                let s = crate::pool::singular_values(h, v.band).ok()?;
                let kk = h.rows().min(h.cols());
                Some(
                    v.grid(
                        "sv",
                        "units/V",
                        (0..kk)
                            .map(|j| t(&format!("{j}"), v.band_of(|l| s[l * kk + j])))
                            .collect(),
                    ),
                )
            }
            MimoQuantity::Cond => {
                if v.condition.is_empty() {
                    return None;
                }
                Some(v.grid(
                    "cond",
                    "",
                    vec![t("condition", v.band_of(|l| v.condition[l]))],
                ))
            }
            MimoQuantity::Mcoh(i) if *i < n_r => {
                if v.coherence.is_empty() {
                    return None;
                }
                Some(v.grid(
                    "mcoh",
                    "",
                    vec![t(
                        "multiple coherence",
                        v.band_of(|l| v.coherence[l * n_r + *i]),
                    )],
                ))
            }
            MimoQuantity::Cap(k) if *k < n_d => {
                let c = v.caps?;
                Some(v.grid(
                    "cap",
                    "dB",
                    vec![t("cap", v.band_of(|l| db(c.factors[l * c.drives + *k])))],
                ))
            }
            MimoQuantity::DofRms => {
                let r = v.response_full?;
                let rms = |g: &HermitianStack, i: usize, s: f64| {
                    let sum: f64 = (v.band.0..v.band.1)
                        .map(|l| g.get(l, i, i).re.max(0.0))
                        .sum();
                    (sum * v.df_hz * s).sqrt()
                };
                Some(Series {
                    name: "dof_rms".into(),
                    unit: "units rms".into(),
                    x: (0..n_r).map(|i| i as f64).collect(),
                    edges: Vec::new(),
                    traces: vec![
                        t("measured", (0..n_r).map(|i| rms(r, i, p)).collect()),
                        t(
                            "reference",
                            (0..n_r).map(|i| rms(v.reference, i, p)).collect(),
                        ),
                    ],
                })
            }
            MimoQuantity::ErrorSpread => {
                let r = v.response_full?;
                let spread = error_spread(v, r)?;
                Some(Series {
                    name: "error_spread".into(),
                    unit: "dB".into(),
                    x: spread.x,
                    edges: spread.edges,
                    traces: vec![
                        t("lowest", spread.lowest),
                        t("median", spread.median),
                        t("highest", spread.highest),
                        t("alarm upper", spread.alarm_upper),
                        t("alarm lower", spread.alarm_lower),
                        t("abort upper", spread.abort_upper),
                        t("abort lower", spread.abort_lower),
                        t("over own abort", spread.over),
                        t("under own abort", spread.under),
                        t("limits differ", spread.differ),
                    ],
                })
            }
            MimoQuantity::OutOfTolerance => {
                if v.tolerance.is_empty() {
                    return None;
                }
                let of = |f: fn(&ToleranceLoop) -> f64| v.tolerance.iter().map(f).collect();
                Some(Series {
                    name: "out_of_tolerance".into(),
                    unit: "%".into(),
                    x: of(|l| l.time_s),
                    edges: Vec::new(),
                    traces: vec![
                        t("outside alarm", of(|l| l.outside_alarm_pct)),
                        t("outside abort", of(|l| l.outside_abort_pct)),
                        t("worst outside abort", of(|l| l.worst_outside_abort_pct)),
                        t("trip", of(|l| l.trip_pct)),
                    ],
                })
            }
            MimoQuantity::Trace => {
                let r = v.response_full?;
                Some(v.grid(
                    "trace",
                    "units^2/Hz",
                    vec![
                        t("measured", v.band_of(|l| r.trace(l) * p)),
                        t("reference", v.band_of(|l| v.reference.trace(l) * p)),
                    ],
                ))
            }
            MimoQuantity::PredDriveRms(k) if *k < n_d => {
                let pr = v.prediction?;
                Some(Series {
                    name: "pred_drive_rms".into(),
                    unit: "V rms".into(),
                    x: vec![*k as f64],
                    edges: Vec::new(),
                    traces: vec![
                        t("predicted", vec![pr.drive_rms[*k]]),
                        t("ceiling", vec![pr.ceilings[*k]]),
                    ],
                })
            }
            MimoQuantity::PredErrorDb(i) if *i < n_r => {
                let pr = v.prediction?;
                Some(Series {
                    name: "pred_error_db".into(),
                    unit: "dB".into(),
                    x: vec![*i as f64],
                    edges: Vec::new(),
                    traces: vec![t("predicted rms error", vec![pr.error_db[*i]])],
                })
            }
            MimoQuantity::LawDiagnostic { key, index } => {
                let d = v.diagnostics.iter().find(|d| &d.key == key)?;
                let pick = |vals: &[f64], width: usize, idx: Option<usize>| -> Option<Vec<f64>> {
                    let i = idx?;
                    if i >= width || vals.len() != v.lines * width {
                        return None;
                    }
                    Some(v.band_of(|l| vals[l * width + i]))
                };
                match &d.data {
                    DiagnosticData::Scalar(x) => Some(Series {
                        name: key.clone(),
                        unit: String::new(),
                        x: vec![0.0],
                        edges: Vec::new(),
                        traces: vec![t(key, vec![*x])],
                    }),
                    DiagnosticData::PerLine(vals) if vals.len() == v.lines => {
                        Some(v.grid(key, "", vec![t(key, v.band_of(|l| vals[l]))]))
                    }
                    DiagnosticData::PerControlLine(vals) => {
                        Some(v.grid(key, "", vec![t(key, pick(vals, n_r, *index)?)]))
                    }
                    DiagnosticData::PerDriveLine(vals) => {
                        let w = vals.len() / v.lines.max(1);
                        Some(v.grid(key, "", vec![t(key, pick(vals, w, *index)?)]))
                    }
                    _ => None,
                }
            }
            _ => None,
        }
    }
}

impl MimoRandomService {
    /// Every quantity name the service answers, for a screen's subscription list.
    pub fn quantity_names() -> &'static [&'static str] {
        &[
            "psd",
            "ref",
            "noise",
            "coh",
            "phase",
            "csd_mag",
            "error_db",
            "coh_error",
            "drive_psd",
            "drive_coh",
            "frf",
            "sv",
            "cond",
            "mcoh",
            "cap",
            "dof_rms",
            "trace",
            "pred_drive_rms",
            "pred_error_db",
            "law_diagnostic",
        ]
    }
}

/// The error spread's columns, one per envelope group, each flat across its group's lines
/// (`edges`, one more than the columns). Groups that do not meet are kept apart by a column of
/// NaN across the lines between them, so no step is drawn over lines that were not judged.
struct Spread {
    x: Vec<f64>,
    edges: Vec<f64>,
    lowest: Vec<f64>,
    median: Vec<f64>,
    highest: Vec<f64>,
    alarm_upper: Vec<f64>,
    alarm_lower: Vec<f64>,
    abort_upper: Vec<f64>,
    abort_lower: Vec<f64>,
    over: Vec<f64>,
    under: Vec<f64>,
    differ: Vec<f64>,
}

/// Per envelope group, each control's error as the envelope judges it (the group's
/// mean response against its mean reference, dB), and its spread across the
/// controls. A control's limits are the means of its lines' limits, in dB against
/// its mean reference; the lines drawn are the tightest control's on each side,
/// widened by the soft start's relaxation. Where the controls' limits differ, a
/// control past the drawn line can be inside its own, so each control's error is
/// also judged against its own abort lines, and that is what marks a group out.
/// `None` when nothing could be judged.
fn error_spread(v: &View<'_>, r: &HermitianStack) -> Option<Spread> {
    let n_r = v.n_r;
    let tol = v.tolerances;
    let relax = v.envelope_relax_db;
    let mut out = Spread {
        x: Vec::new(),
        edges: Vec::new(),
        lowest: Vec::new(),
        median: Vec::new(),
        highest: Vec::new(),
        alarm_upper: Vec::new(),
        alarm_lower: Vec::new(),
        abort_upper: Vec::new(),
        abort_lower: Vec::new(),
        over: Vec::new(),
        under: Vec::new(),
        differ: Vec::new(),
    };
    let mean = |it: &mut dyn Iterator<Item = f64>| {
        let (sum, n) = it
            .filter(|x| !x.is_nan())
            .fold((0.0, 0usize), |(s, n), x| (s + x, n + 1));
        if n == 0 {
            f64::NAN
        } else {
            sum / n as f64
        }
    };
    for &(first, end) in v.envelope_groups {
        let mut errors = Vec::with_capacity(n_r);
        let (mut au, mut al, mut bu, mut bl) = (
            f64::INFINITY,
            f64::NEG_INFINITY,
            f64::INFINITY,
            f64::NEG_INFINITY,
        );
        let (mut over, mut under) = (false, false);
        // each side's loosest line, against the tightest kept above
        let (mut au_w, mut al_w, mut bu_w, mut bl_w) = (
            f64::NEG_INFINITY,
            f64::INFINITY,
            f64::NEG_INFINITY,
            f64::INFINITY,
        );
        for i in 0..n_r {
            let reference = mean(&mut (first..end).map(|l| v.reference.get(l, i, i).re));
            if reference.is_nan() || reference <= 0.0 {
                continue;
            }
            let response = mean(&mut (first..end).map(|l| r.get(l, i, i).re));
            let e = db(response / reference);
            if e.is_finite() {
                errors.push(e);
            }
            let side = |limits: &[f64]| {
                db(mean(&mut (first..end).map(|l| limits[l * n_r + i])) / reference)
            };
            let up = |acc: &mut f64, x: f64| {
                if x.is_finite() {
                    *acc = acc.min(x)
                }
            };
            let down = |acc: &mut f64, x: f64| {
                if x.is_finite() {
                    *acc = acc.max(x)
                }
            };
            let (a_u, a_l, b_u, b_l) = (
                side(&tol.alarm_upper),
                side(&tol.alarm_lower),
                side(&tol.abort_upper),
                side(&tol.abort_lower),
            );
            up(&mut au, a_u);
            down(&mut al, a_l);
            up(&mut bu, b_u);
            down(&mut bl, b_l);
            down(&mut au_w, a_u);
            up(&mut al_w, a_l);
            down(&mut bu_w, b_u);
            up(&mut bl_w, b_l);
            if e.is_finite() {
                over |= b_u.is_finite() && e > b_u + relax;
                under |= b_l.is_finite() && e < b_l - relax;
            }
        }
        let apart = |tight: f64, loose: f64| tight.is_finite() && loose - tight > 1e-6;
        let differ = apart(au, au_w) || apart(al_w, al) || apart(bu, bu_w) || apart(bl_w, bl);
        if errors.is_empty() {
            continue;
        }
        errors.sort_by(f64::total_cmp);
        let k = errors.len();
        let median = if k % 2 == 1 {
            errors[k / 2]
        } else {
            0.5 * (errors[k / 2 - 1] + errors[k / 2])
        };
        let wide = |x: f64, by: f64| if x.is_finite() { x + by } else { f64::NAN };
        let (lower, upper) = ((first as f64 - 0.5) * v.df_hz, (end as f64 - 0.5) * v.df_hz);
        match out.edges.last().copied() {
            None => out.edges.push(lower),
            Some(last) if last < lower => {
                out.x.push(0.5 * (last + lower));
                out.edges.push(lower);
                for col in [
                    &mut out.lowest,
                    &mut out.median,
                    &mut out.highest,
                    &mut out.alarm_upper,
                    &mut out.alarm_lower,
                    &mut out.abort_upper,
                    &mut out.abort_lower,
                    &mut out.over,
                    &mut out.under,
                    &mut out.differ,
                ] {
                    col.push(f64::NAN);
                }
            }
            Some(_) => {}
        }
        out.edges.push(upper);
        out.x
            .push(mean(&mut (first..end).map(|l| l as f64 * v.df_hz)));
        out.lowest.push(errors[0]);
        out.median.push(median);
        out.highest.push(errors[k - 1]);
        out.alarm_upper.push(wide(au, relax));
        out.alarm_lower.push(wide(al, -relax));
        out.abort_upper.push(wide(bu, relax));
        out.abort_lower.push(wide(bl, -relax));
        let flag = |b: bool| if b { 1.0 } else { 0.0 };
        out.over.push(flag(over));
        out.under.push(flag(under));
        out.differ.push(flag(differ));
    }
    (!out.x.is_empty()).then_some(out)
}
