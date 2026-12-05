//! The built-in MIMO TWR laws as the core's law: [`BuiltinFactory`] reads a
//! law's checked parameters with the SDK's one constructor
//! (`twr_mimo::builtin::config`) and builds the law math's law for each run,
//! the code each built-in law file runs, so a parameter means the same
//! mathematics on either side.
//!
//! A built-in law works on whatever span a call carries. When the setup
//! splits the record (as it does for a law file over the per-call cap) the
//! core calls it once per segment through [`crate::segment::call_whole`],
//! exactly as it calls the law file, and the two give the same drive.

use hertzforge_law_sdk::twr_mimo::builtin::{self, BuiltLaw, Config, LawDecl};
use hertzforge_law_sdk::twr_mimo::math::followed::Span;
use hertzforge_law_sdk::twr_mimo::Outputs;
use hertzforge_law_sdk::Params;
use hertzforge_mimo_twr::{
    check_law_accepts, drive_len_rule, LawDescriptor, LawFault, LawKind, LawManifest, LawValue,
    MimoShape, MimoTwrLaw, MimoTwrLawFactory, PlayInputs, PlayKind, PlayOutputs, Setup,
};
use hertzforge_mimo_twr_law_math::{Context, Model, Shape};

/// The law math's model of a setup: the identification's response on its own
/// grid with its trusted mask.
pub fn law_model(setup: &Setup) -> Model {
    let m = &setup.model;
    Model {
        df_hz: m.grid_df_hz,
        lines: m.lines(),
        controls: setup.controls,
        drives: setup.drives,
        response: m.response.data().to_vec(),
        trusted: m.trusted.clone(),
    }
}

/// The law math's context of a setup: the rate, the band and the weights.
pub fn law_context(setup: &Setup) -> Context {
    Context {
        fs_hz: setup.fs_hz,
        band_hz: (setup.band_lo_hz, setup.band_hi_hz),
        weights: setup.weights.clone(),
    }
}

/// The law math's shape as the core's.
pub fn core_shape(s: Shape) -> MimoShape {
    match s {
        Shape::Square => MimoShape::Square,
        Shape::Tall => MimoShape::MoreControlsThanDrives,
        Shape::Wide => MimoShape::FewerControlsThanDrives,
    }
}

/// A built-in declaration's manifest as the core states it.
pub fn decl_manifest(d: &LawDecl) -> LawManifest {
    LawManifest {
        shapes: d.shapes.iter().map(|s| core_shape(*s)).collect(),
        changes_model: d.changes_model,
        max_record_len: d.max_record_len,
        segmented: d.segmented,
        values: d.value_keys().into_iter().map(String::from).collect(),
    }
}

/// An SDK parameter value as it is recorded.
fn value_json(v: &hertzforge_law_sdk::ParamValue) -> serde_json::Value {
    use hertzforge_law_sdk::ParamValue as V;
    match v {
        V::Number(x) => serde_json::json!(x),
        V::Integer(x) => serde_json::json!(x),
        V::Toggle(x) => serde_json::json!(x),
        V::Choice(x) => serde_json::json!(x),
        V::PerChannel(x) => serde_json::json!(x),
        V::Curve(c) => serde_json::json!(c
            .iter()
            .map(|b| [b.frequency_hz, b.value])
            .collect::<Vec<_>>()),
    }
}

/// Builds a built-in law for each run, with its parameter values.
#[derive(Debug, Clone)]
pub struct BuiltinFactory {
    decl: &'static LawDecl,
    params: Params,
    config: Config,
}

impl BuiltinFactory {
    /// The built-in law `decl` with `params`, every declared key present
    /// (checked by [`crate::resolve_builtin_with`], or the declaration's
    /// defaults with changes).
    pub fn new(decl: &'static LawDecl, params: Params) -> Result<Self, String> {
        let config = builtin::config(decl.id, &params)?;
        Ok(BuiltinFactory {
            decl,
            params,
            config,
        })
    }

    /// The law's declaration.
    pub fn decl(&self) -> &'static LawDecl {
        self.decl
    }

    /// The parameter values the law is built with.
    pub fn params(&self) -> &Params {
        &self.params
    }
}

impl MimoTwrLawFactory for BuiltinFactory {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        check_law_accepts(&self.manifest(), setup, LawKind::Builtin)
            .map_err(|e| LawFault::Failed(e.to_string()))?;
        let segments = setup.segment_count();
        let law = self
            .config
            .build_for_calls(
                &law_model(setup),
                &law_context(setup),
                &setup.model.coherence,
                setup.model.coherence_floor,
                setup.call_len(),
                segments,
            )
            .map_err(|r| LawFault::Failed(format!("{}: {r}", r.name())))?;
        Ok(Box::new(NativeLaw {
            name: self.decl.name,
            law,
            drives: setup.drives.max(1),
            segments,
        }))
    }

    fn describe(&self) -> LawDescriptor {
        let mut params = serde_json::Map::new();
        for p in &self.params.0 {
            params.insert(p.key.clone(), value_json(&p.value));
        }
        LawDescriptor {
            id: self.decl.id.into(),
            name: self.decl.name.into(),
            version: self.decl.version.into(),
            sha256: None,
            params: serde_json::Value::Object(params),
        }
    }

    fn manifest(&self) -> LawManifest {
        decl_manifest(self.decl)
    }

    fn kind(&self) -> LawKind {
        LawKind::Builtin
    }
}

/// A built-in law built for one run.
pub struct NativeLaw {
    name: &'static str,
    law: BuiltLaw,
    drives: usize,
    /// Calls a play, for the span each call covers.
    segments: usize,
}

impl NativeLaw {
    /// The law math's law.
    pub fn law(&self) -> &BuiltLaw {
        &self.law
    }

    fn span(&self, inputs: &PlayInputs<'_>) -> Span {
        Span {
            index: inputs.segment_index,
            count: self.segments,
        }
    }

    fn answer(&self, step: Outputs, out: &mut PlayOutputs) -> Result<(), LawFault> {
        let len = out.drive.len() / self.drives;
        if let Some(rule) = drive_len_rule(step.drive.len(), self.drives, len) {
            return Err(LawFault::BadOutput(rule));
        }
        out.drive.copy_from_slice(&step.drive);
        out.values = step
            .values
            .into_iter()
            .map(|(key, value)| LawValue { key, value })
            .collect();
        Ok(())
    }
}

impl MimoTwrLaw for NativeLaw {
    fn name(&self) -> &str {
        self.name
    }

    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        let span = self.span(inputs);
        let step = self
            .law
            .seed_call(inputs.reference, span)
            .map_err(|r| LawFault::Failed(format!("{}: {r}", r.name())))?;
        self.answer(step, out)
    }

    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        if inputs.kind == PlayKind::Seed {
            return self.seed(inputs, out);
        }
        let span = self.span(inputs);
        let step = self
            .law
            .iterate_call(
                inputs.reference,
                inputs.response,
                inputs.drive_in_force,
                inputs.rung_db,
                span,
            )
            .map_err(|r| LawFault::Failed(format!("{}: {r}", r.name())))?;
        self.answer(step, out)
    }
}
