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
    state: Option<Vec<bool>>,
}

impl BroydenCongruenceLaw {
    /// The law for `setup`.
    pub fn new(setup: &MimoSetup) -> Result<Self, LawError> {
        setup.check()?;
        Ok(BroydenCongruenceLaw {
            setup: setup.clone(),
            drive: None,
            state: None,
        })
    }

    /// The caller relies on the next call controlling the in-band lines marked true in `input`, and no others.
    pub(crate) fn step_only(&mut self, input: Vec<bool>) {
        self.state = Some(input);
    }

    /// The caller's test relies on reading back what [`Self::step_only`] was last given.
    #[cfg(test)]
    pub(crate) fn state(&self) -> Option<&[bool]> {
        self.state.as_deref()
    }

    /// The caller relies on in-band line `index` starting afresh from that line of `input`, which holds the in-band lines.
    pub(crate) fn start_from(&mut self, index: usize, input: &HermitianStack) {
        let line = self.setup.band.0 + index;
        if let Some(drive) = self.drive.as_mut() {
            for r in 0..input.n() {
                for c in r..input.n() {
                    drive.set(line, r, c, input.get(index, r, c));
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
