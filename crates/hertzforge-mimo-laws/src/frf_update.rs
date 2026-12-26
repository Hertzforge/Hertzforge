//! The FRF a law works from while the structure is under test: one routine for
//! every built-in law.
//!
//! The controller hands a law each loop's own spectra ([`LoopSpectra`]), not an
//! FRF: a loop is often shorter than the number of drives, and no FRF can be
//! formed from it alone. [`FrfUpdater`] averages the spectra over loops and
//! forms the FRF from the average, `H1 = S_yv S_vv^-1`, so a loop counts by what
//! it measured. [`WithFrfUpdate`] puts it in front of any law: the law reads
//! `frf` and `multiple_coherence` as it always has.
//!
//! # From the identification's FRF to the updates
//!
//! The run starts on the identification's FRF. The measured FRF's share then
//! grows evenly, loop by loop, until after `updates` loops it has replaced the
//! identification's completely. From then on it is a running average with a
//! memory of that many loops, so it follows a structure whose modes move with
//! level.
//!
//! A combination of drives the average has not excited (below
//! [`FrfUpdateSettings::rcond`] of the strongest on its line) is not measured.
//! The FRF keeps the last value measured there, the identification's until there
//! is one.
//!
//! # Keeping the FRF measurable
//!
//! From the first measured loop on, the law's drive is held above a least drive
//! and under a most correlation (`excitation.rs`), so every loop measures every
//! drive. Both are judged with the FRF the law itself used: the
//! identification's is wrong on a structure that has moved, and scaling a drive
//! by it undoes what the update corrected.
//!
//! While the FRF is held no loop's spectra arrive, and the law runs exactly as
//! it would without the update.

use crate::excitation::keep_measurable;
use crate::spec::{DiagDecl, DiagKind, LawSpec, ParamDecl, ParamKindDecl, ParamVal};
use crate::support::{band_hermitian, band_matrix, over_line_chunks};
use crate::BuiltinMimoLaw;
use hertzforge_sdm::law::{
    DiagnosticData, DiagnosticValue, LawError, LoopSpectra, MimoControlLaw, MimoInput,
    MimoLoopInputs, MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::linalg::{self, Regularization};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

/// The settings of the shared FRF update.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct FrfUpdateSettings {
    /// Loops until the identification's FRF is replaced, and the memory of the
    /// running average after that.
    pub updates: u32,
    /// The least power on every drive, as a fraction of the line's mean drive
    /// power. 0 is no floor.
    pub min_drive: f64,
    /// The most of any drive's power the other drives may predict. 1 is no limit.
    pub max_correlation: f64,
}

/// The setting that says how many loops replace the identification's FRF.
pub const FRF_UPDATES: &str = "frf_updates";

/// The keys of the settings every law with the update declares. They act only
/// while the FRF is updated during the run.
pub const FRF_UPDATE_PARAMS: [&str; 3] =
    [FRF_UPDATES, "frf_min_drive_percent", "frf_max_correlation"];

impl Default for FrfUpdateSettings {
    fn default() -> Self {
        FrfUpdateSettings {
            updates: 30,
            min_drive: 0.01,
            max_correlation: 0.99,
        }
    }
}

impl FrfUpdateSettings {
    /// The settings as parameters, for a law's declaration.
    pub fn params() -> Vec<ParamDecl> {
        let d = FrfUpdateSettings::default();
        let [updates, min_drive, max_correlation] = FRF_UPDATE_PARAMS;
        vec![
            ParamDecl {
                key: updates,
                label: "Updates to replace the System ID FRF",
                help: "Each loop's measurement is averaged into the FRF the law works from. After \
                       this many loops the measured FRF has replaced System ID's completely, and \
                       from then on it is a running average over about this many loops. Fewer \
                       follow the structure sooner; more average out more noise.",
                kind: ParamKindDecl::Integer {
                    unit: "loops",
                    min: 1,
                    max: 10_000,
                    step: 1,
                    default: i64::from(d.updates),
                },
            },
            ParamDecl {
                key: min_drive,
                label: "Minimum drive",
                help: "Every shaker keeps at least this much of the mean drive power on each \
                       frequency line, so its FRF can be measured. 0 turns it off.",
                kind: ParamKindDecl::Number {
                    unit: "%",
                    min: 0.0,
                    max: 50.0,
                    step: 0.5,
                    default: 100.0 * d.min_drive,
                },
            },
            ParamDecl {
                key: max_correlation,
                label: "Maximum shaker correlation",
                help: "At most this much of any shaker's power may be predictable from the other \
                       shakers, as a multiple coherence, so the shakers can be told apart. 1 turns \
                       it off.",
                kind: ParamKindDecl::Number {
                    unit: "",
                    min: 0.0,
                    max: 1.0,
                    step: 0.01,
                    default: d.max_correlation,
                },
            },
        ]
    }

    /// Take the update's own values out of a law's parameters; the rest are
    /// returned for the law.
    pub fn split(
        params: &[(String, ParamVal)],
    ) -> Result<(FrfUpdateSettings, Vec<(String, ParamVal)>), LawError> {
        let mut s = FrfUpdateSettings::default();
        let mut rest = Vec::with_capacity(params.len());
        let [updates, min_drive, max_correlation] = FRF_UPDATE_PARAMS;
        for (key, v) in params {
            if key == updates {
                s.updates = v.integer(key)?.clamp(1, i64::from(u32::MAX)) as u32;
            } else if key == min_drive {
                s.min_drive = v.number(key)? / 100.0;
            } else if key == max_correlation {
                s.max_correlation = v.number(key)?;
            } else {
                rest.push((key.clone(), v.clone()));
            }
        }
        s.check()?;
        Ok((s, rest))
    }

    /// Refuse settings no update can use.
    pub fn check(&self) -> Result<(), LawError> {
        if self.updates == 0 {
            return Err(LawError("the FRF update needs at least 1 loop".into()));
        }
        if !(0.0..=0.5).contains(&self.min_drive) {
            return Err(LawError(format!(
                "the minimum drive is {} % of the mean drive power; it is from 0 (off) to 50",
                100.0 * self.min_drive
            )));
        }
        if !(0.0..=1.0).contains(&self.max_correlation) {
            return Err(LawError(format!(
                "the maximum shaker correlation is {}; it is from 0 (independent drives) to 1 (off)",
                self.max_correlation
            )));
        }
        Ok(())
    }

    /// Whether either floor changes a drive.
    pub fn holds_a_floor(&self) -> bool {
        self.min_drive > 0.0 || self.max_correlation < 1.0
    }

    /// Drive combinations below this fraction of the line's strongest are not
    /// measured: a tenth of the weakest combination the two floors leave among
    /// `drives` drives, so what they put there is used. With either floor off a
    /// combination may be empty, and the estimate's usual truncation applies.
    pub fn rcond(&self, drives: usize) -> f64 {
        if self.min_drive > 0.0 && self.max_correlation < 1.0 {
            (0.1 * (1.0 - self.max_correlation) * self.min_drive / drives.max(1) as f64)
                .clamp(1e-9, 1e-3)
        } else {
            1e-3
        }
    }
}

/// The averaged spectra and the FRF they give, over one run.
pub struct FrfUpdater {
    settings: FrfUpdateSettings,
    band: (usize, usize),
    average: Option<LoopSpectra>,
    count: u32,
    identified: MatrixStack,
    /// The FRF from the spectra alone, on every drive combination measured so far.
    measured: MatrixStack,
    in_force: MatrixStack,
    coherence: Option<Vec<f64>>,
}

fn blend(into: &mut [C64], from: &[C64], w: f64) {
    for (a, b) in into.iter_mut().zip(from) {
        *a = *a * (1.0 - w) + *b * w;
    }
}

fn blend_hermitian(
    into: &mut HermitianStack,
    from: &HermitianStack,
    w: f64,
) -> Result<(), LawError> {
    let mut data = into.data().to_vec();
    blend(&mut data, from.data(), w);
    *into = HermitianStack::from_packed(into.lines(), into.n(), data)
        .map_err(|e| LawError(format!("the FRF update: {e}")))?;
    Ok(())
}

impl FrfUpdater {
    /// Starting from the identification's FRF.
    pub fn new(
        identified: &MatrixStack,
        band: (usize, usize),
        settings: FrfUpdateSettings,
    ) -> FrfUpdater {
        FrfUpdater {
            settings,
            band,
            average: None,
            count: 0,
            identified: identified.clone(),
            measured: identified.clone(),
            in_force: identified.clone(),
            coherence: None,
        }
    }

    /// The FRF to work from.
    pub fn frf(&self) -> &MatrixStack {
        &self.in_force
    }

    /// The multiple coherence of the averaged spectra once they have replaced
    /// the identification; before that the identification's own applies.
    pub fn coherence(&self) -> Option<&[f64]> {
        self.coherence.as_deref()
    }

    /// Loops taken in.
    pub fn updates(&self) -> u32 {
        self.count
    }

    /// Take in one loop's spectra. A loop holding a value that is not a number,
    /// or no frames, is left out and the FRF stays as it was.
    pub fn update(&mut self, loop_: &LoopSpectra) -> Result<(), LawError> {
        let (lines, nc, nd) = self.identified.dims();
        if (loop_.response.lines(), loop_.response.n()) != (lines, nc)
            || loop_.response_drive.dims() != (lines, nc, nd)
            || (loop_.drive.lines(), loop_.drive.n()) != (lines, nd)
        {
            return Err(LawError(format!(
                "the loop's spectra do not match the FRF's {lines} lines of {nc} controls by {nd} drives"
            )));
        }
        let finite = |d: &[C64]| d.iter().all(|x| x.re.is_finite() && x.im.is_finite());
        if loop_.frames == 0
            || !finite(loop_.response.data())
            || !finite(loop_.response_drive.data())
            || !finite(loop_.drive.data())
        {
            return Ok(());
        }
        let updates = self.settings.updates.max(1);
        self.count = self.count.saturating_add(1);
        let k = f64::from(self.count);
        // A plain mean until it holds as many loops as an exponential average of this
        // memory does, then that average.
        let alpha = (1.0 / k).max(2.0 / (f64::from(updates) + 1.0));
        match self.average.as_mut() {
            None => self.average = Some(loop_.clone()),
            Some(a) => {
                blend_hermitian(&mut a.response, &loop_.response, alpha)?;
                blend(
                    a.response_drive.data_mut(),
                    loop_.response_drive.data(),
                    alpha,
                );
                blend_hermitian(&mut a.drive, &loop_.drive, alpha)?;
                a.frames += loop_.frames;
            }
        }
        self.measure()?;
        let share = (k / f64::from(updates)).min(1.0);
        self.in_force = self.identified.clone();
        blend(self.in_force.data_mut(), self.measured.data(), share);
        if share < 1.0 {
            self.coherence = None;
        }
        Ok(())
    }

    /// Hold the least drive and the most correlation under `drive`, so the next loop's
    /// spectra still measure every drive's column. `inputs` are the ones the drive was
    /// solved from, their `frf` the one the law used: a changed line is scaled so the
    /// response that FRF predicts does not rise. Returns the lines changed, none until
    /// a loop has been taken in.
    pub fn keep_measurable(
        &self,
        inputs: &MimoLoopInputs<'_>,
        drive: &mut HermitianStack,
    ) -> Result<usize, LawError> {
        if self.count == 0 {
            return Ok(0);
        }
        let mut reference = Vec::with_capacity(inputs.reference.lines() * inputs.reference.n());
        for line in 0..inputs.reference.lines() {
            reference.extend(inputs.reference.diagonal(line));
        }
        keep_measurable(drive, inputs.frf, &reference, inputs.band, &self.settings)
            .map_err(|e| LawError(format!("the least drive and most correlation: {e}")))
    }

    /// The FRF and coherence of the averaged spectra, line by line.
    fn measure(&mut self) -> Result<(), LawError> {
        let Some(average) = self.average.as_ref() else {
            return Ok(());
        };
        let (_, nc, nd) = self.measured.dims();
        let reg = Regularization::Truncated {
            rcond: self.settings.rcond(nd),
        };
        let (first, nb) = (self.band.0, self.band.1 - self.band.0);
        // Each line's FRF, then its coherences, in one row so one pass fills both.
        let per = nc * nd + nc;
        let mut out = vec![C64::new(0.0, 0.0); nb * per];
        let previous = &self.measured;
        let done = over_line_chunks(&mut out, per, nb, |at, chunk| {
            let lines = (first + at, first + at + chunk.len() / per);
            let s_yv = band_matrix(&average.response_drive, lines);
            let s_vv = band_hermitian(&average.drive, lines);
            let s_yy = band_hermitian(&average.response, lines);
            let h = linalg::h1_frf(&s_yv, &s_vv, reg)?;
            let (kept, _) = linalg::h1_unexcited_part(&s_vv, reg, &band_matrix(previous, lines))?;
            let coherence = linalg::multiple_coherence(&s_yy, &s_yv, &s_vv, reg)?;
            for (i, row) in chunk.chunks_mut(per).enumerate() {
                let (frf, coh) = row.split_at_mut(nc * nd);
                let at = i * nc * nd;
                for ((v, m), k) in frf.iter_mut().zip(&h.data()[at..]).zip(&kept.data()[at..]) {
                    *v = m + k;
                }
                for (v, c) in coh.iter_mut().zip(&coherence[i * nc..]) {
                    *v = C64::new(*c, 0.0);
                }
            }
            Ok::<(), linalg::LinalgError>(())
        });
        for d in done {
            d.map_err(|e| LawError(format!("the FRF update: {e}")))?;
        }
        let mut coherence = vec![0.0; self.measured.lines() * nc];
        let h = self.measured.data_mut();
        for (i, row) in out.chunks(per).enumerate() {
            let line = first + i;
            h[line * nc * nd..(line + 1) * nc * nd].copy_from_slice(&row[..nc * nd]);
            for c in 0..nc {
                coherence[line * nc + c] = row[nc * nd + c].re;
            }
        }
        self.coherence = Some(coherence);
        Ok(())
    }
}

/// A law given the shared FRF update: each loop's spectra go to the updater, and
/// the law sees the FRF it gives. Without them (the FRF held) the law sees what
/// the controller passed, and its drive is returned as it is.
pub struct WithFrfUpdate<L> {
    law: L,
    settings: FrfUpdateSettings,
    needs: Vec<MimoInput>,
    updater: Option<FrfUpdater>,
}

impl<L: MimoControlLaw> WithFrfUpdate<L> {
    /// `law`, behind the update.
    pub fn new(law: L, settings: FrfUpdateSettings) -> Self {
        let mut needs = law.needs().to_vec();
        needs.push(MimoInput::LoopSpectra);
        WithFrfUpdate {
            law,
            settings,
            needs,
            updater: None,
        }
    }

    /// The FRF the law works from: the identification's until a loop is measured.
    pub fn frf(&self) -> Option<&MatrixStack> {
        self.updater.as_ref().map(FrfUpdater::frf)
    }
}

impl<L: MimoControlLaw> MimoControlLaw for WithFrfUpdate<L> {
    fn needs(&self) -> &[MimoInput] {
        &self.needs
    }

    fn shapes(&self) -> &[MimoShape] {
        self.law.shapes()
    }

    fn seed(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.updater = Some(FrfUpdater::new(inputs.frf, inputs.band, self.settings));
        Ok(report(self.law.seed(inputs)?, 0, 0))
    }

    fn iterate(&mut self, inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        let Some(updater) = self.updater.as_mut() else {
            return Err(LawError("iterate was called before seed".into()));
        };
        if let Some(spectra) = inputs.loop_spectra {
            updater.update(spectra)?;
        }
        if updater.updates() == 0 {
            return Ok(report(self.law.iterate(inputs)?, 0, 0));
        }
        let mut inputs = inputs.clone();
        inputs.frf = updater.frf();
        if let Some(c) = updater.coherence() {
            inputs.multiple_coherence = c;
        }
        let mut out = self.law.iterate(&inputs)?;
        let raised = updater.keep_measurable(&inputs, &mut out.drive)?;
        Ok(report(out, updater.updates(), raised))
    }

    fn control_bands(&self) -> Option<Vec<(usize, usize)>> {
        self.law.control_bands()
    }
}

const UPDATES_KEY: &str = FRF_UPDATES;
const RAISED_KEY: &str = "frf_raised_lines";

/// The law's result with the update's two diagnostics.
fn report(mut out: MimoLoopOutputs, updates: u32, raised: usize) -> MimoLoopOutputs {
    for (key, n) in [
        (UPDATES_KEY, f64::from(updates)),
        (RAISED_KEY, raised as f64),
    ] {
        out.diagnostics.push(DiagnosticValue {
            key: key.into(),
            data: DiagnosticData::Scalar(n),
        });
    }
    out
}

impl<L: BuiltinMimoLaw> BuiltinMimoLaw for WithFrfUpdate<L> {
    fn spec() -> LawSpec {
        let mut spec = L::spec();
        spec.params.extend(FrfUpdateSettings::params());
        spec.needs.push(MimoInput::LoopSpectra);
        for (key, label, help) in [
            (
                UPDATES_KEY,
                "FRF updates",
                "The loops averaged into the FRF the law works from so far.",
            ),
            (
                RAISED_KEY,
                "Lines raised for the FRF",
                "The lines where the minimum drive or the maximum shaker correlation changed \
                 the drive on this loop.",
            ),
        ] {
            spec.diagnostics.push(DiagDecl {
                key,
                label,
                unit: "",
                help,
                kind: DiagKind::Scalar,
            });
        }
        spec
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        let (settings, rest) = FrfUpdateSettings::split(params)?;
        Ok(WithFrfUpdate::new(L::build(setup, &rest)?, settings))
    }
}
