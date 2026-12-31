//! Law 9: the Broyden congruence law. Not written yet: this file holds only the interface
//! the crate, the catalog and the optimal diagonal law use.

use crate::pinv::ALL_SHAPES;
use crate::spec::{LawSpec, ParamVal};
use crate::BuiltinMimoLaw;
use hertzforge_sdm::law::{
    LawError, MimoControlLaw, MimoInput, MimoLoopInputs, MimoLoopOutputs, MimoSetup, MimoShape,
};
use hertzforge_sdm::HermitianStack;

/// The Broyden congruence law for one run.
pub struct BroydenCongruenceLaw {
    setup: MimoSetup,
    drive: Option<HermitianStack>,
    only: Option<Vec<bool>>,
}

impl BroydenCongruenceLaw {
    /// The law for `setup`.
    pub fn new(setup: &MimoSetup) -> Result<Self, LawError> {
        setup.check()?;
        Ok(BroydenCongruenceLaw {
            setup: setup.clone(),
            drive: None,
            only: None,
        })
    }

    /// The caller relies on: from the next call, only the in-band lines `on` holds are controlled.
    pub(crate) fn step_only(&mut self, on: Vec<bool>) {
        self.only = Some(on);
    }

    /// The lines [`Self::step_only`] set.
    #[cfg(test)]
    pub(crate) fn only(&self) -> Option<&[bool]> {
        self.only.as_deref()
    }

    /// The caller relies on: in-band line `i` starts afresh from line `i` of `drive`, a stack of in-band lines.
    pub(crate) fn start_from(&mut self, i: usize, drive: &HermitianStack) {
        let line = self.setup.band.0 + i;
        if let Some(own) = self.drive.as_mut() {
            for r in 0..drive.n() {
                for c in r..drive.n() {
                    own.set(line, r, c, drive.get(i, r, c));
                }
            }
        }
    }

    fn unchanged(&self) -> Result<MimoLoopOutputs, LawError> {
        let drive = self
            .drive
            .clone()
            .ok_or_else(|| LawError("iterate was called before seed".into()))?;
        Ok(MimoLoopOutputs {
            drive,
            diagnostics: Vec::new(),
        })
    }
}

impl MimoControlLaw for BroydenCongruenceLaw {
    fn needs(&self) -> &[MimoInput] {
        &[]
    }

    fn shapes(&self) -> &[MimoShape] {
        &ALL_SHAPES
    }

    fn seed(&mut self, _inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.drive = Some(HermitianStack::zeros(self.setup.lines, self.setup.drives));
        self.unchanged()
    }

    fn iterate(&mut self, _inputs: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.unchanged()
    }
}

impl BuiltinMimoLaw for BroydenCongruenceLaw {
    fn spec() -> LawSpec {
        LawSpec {
            name: "Broyden congruence",
            version: "0.0.0",
            author: "N. Hunter",
            summary: "Not written yet: it returns no drive.",
            params: Vec::new(),
            diagnostics: Vec::new(),
            shapes: ALL_SHAPES.to_vec(),
            needs: Vec::new(),
        }
    }

    fn build(setup: &MimoSetup, params: &[(String, ParamVal)]) -> Result<Self, LawError> {
        if let Some((key, _)) = params.first() {
            return Err(LawError(format!("parameter `{key}` is not declared")));
        }
        Self::new(setup)
    }
}
