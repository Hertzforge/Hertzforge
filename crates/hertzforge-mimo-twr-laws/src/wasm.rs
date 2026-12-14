//! A MIMO TWR law file as the core's law: [`WasmTwrMimoLaw`] implements
//! [`MimoTwrLaw`] over the law host's contained instance, and
//! [`WasmTwrMimoLawFactory`] builds one for each run.
//!
//! The setup is sent once, when the law is built. Each call carries the span
//! it covers (the whole record, or one segment of it), so the segmented call
//! of [`crate::segment::call_whole`] drives a law file and a built-in law
//! the same way.

use hertzforge_law_host::twr_mimo::{
    Complex, ControlVerdict, LimitBound, MatrixStack, MimoTwrInputs, MimoTwrOutputs, MimoTwrSetup,
    Model, PlayKind as HostKind, PlayVerdict, Segmenting, TwrShape, TwrTolerance,
};
use hertzforge_law_host::{
    LawError, LoadedTwrMimoLaw, Param, ParamValue, TwrMimoLawInstance, TwrMimoOutputRule,
};
use hertzforge_mimo_twr::{
    drive_len_rule, LawDescriptor, LawFault, LawKind, LawManifest, LawValue, MimoShape, MimoTwrLaw,
    MimoTwrLawFactory, ModelChange, OutputRule, PlayInputs, PlayKind, PlayOutputs, Setup,
};
use hertzforge_sdm::C64;
use std::time::Duration;

/// The default budget of a law file's constructor, seconds. A built-in law
/// prepares its model when it is built (the floor of `paired` reads every
/// line of the grid); the largest setup's model is 24 x 12 on 8193 lines.
pub const DEFAULT_BUILD_BUDGET_S: f64 = 60.0;

/// A law host error as the core's [`LawFault`]. A refused output keeps the
/// host's rule by the core's name, the wrong drive count under its own.
pub fn twr_mimo_law_fault(e: &LawError) -> LawFault {
    match e {
        LawError::Deadline { budget } => LawFault::OverBudget {
            took_s: budget.as_secs_f64(),
            budget_s: budget.as_secs_f64(),
        },
        LawError::Memory { .. } => LawFault::OverMemory,
        LawError::Trap(s) | LawError::Poisoned(s) => LawFault::Crashed(s.clone()),
        LawError::BadTwrMimoOutput { rule, .. } => LawFault::BadOutput(output_rule(*rule)),
        other => LawFault::Failed(other.to_string()),
    }
}

/// The host's output rule as the core's.
pub fn output_rule(r: TwrMimoOutputRule) -> OutputRule {
    match r {
        TwrMimoOutputRule::WrongDriveCount => OutputRule::WrongDriveCount,
        TwrMimoOutputRule::WrongLength => OutputRule::WrongLength,
        TwrMimoOutputRule::NonFinite => OutputRule::NonFinite,
        TwrMimoOutputRule::TooManyValues => OutputRule::TooManyValues,
        TwrMimoOutputRule::UndeclaredValue => OutputRule::UndeclaredValue,
        TwrMimoOutputRule::RepeatedValue => OutputRule::RepeatedValue,
        TwrMimoOutputRule::BadModelReport => OutputRule::BadModelReport,
    }
}

/// The core's shape as the law world's.
pub fn host_shape(s: MimoShape) -> TwrShape {
    match s {
        MimoShape::Square => TwrShape::Square,
        MimoShape::MoreControlsThanDrives => TwrShape::MoreControlsThanDrives,
        MimoShape::FewerControlsThanDrives => TwrShape::FewerControlsThanDrives,
    }
}

/// The law world's shape as the core's.
pub fn core_shape(s: TwrShape) -> MimoShape {
    match s {
        TwrShape::Square => MimoShape::Square,
        TwrShape::MoreControlsThanDrives => MimoShape::MoreControlsThanDrives,
        TwrShape::FewerControlsThanDrives => MimoShape::FewerControlsThanDrives,
    }
}

fn c(v: &C64) -> Complex {
    Complex { re: v.re, im: v.im }
}

fn stack(m: &hertzforge_sdm::MatrixStack) -> MatrixStack {
    let (lines, rows, cols) = m.dims();
    MatrixStack {
        lines: lines as u32,
        rows: rows as u32,
        cols: cols as u32,
        data: m.data().iter().map(c).collect(),
    }
}

/// The core's setup as the law world carries it. An identification level
/// that was not measured is not a number.
pub fn host_setup(s: &Setup) -> MimoTwrSetup {
    let m = &s.model;
    MimoTwrSetup {
        controls: s.controls as u32,
        drives: s.drives as u32,
        limits: s.limits as u32,
        fs_hz: s.fs_hz,
        record_len: s.record_len as u32,
        section_start: s.section_start as u32,
        section_len: s.section_len as u32,
        shape: host_shape(s.shape),
        band_lo_hz: s.band_lo_hz,
        band_hi_hz: s.band_hi_hz,
        drive_ceiling_v: s.drive_ceiling_v.clone(),
        model: Model {
            grid_df_hz: m.grid_df_hz,
            lines: m.lines() as u32,
            response: stack(&m.response),
            // The core states no limit channels as a limit response of no
            // lines; the law world as the model's lines of 0 by drives.
            limit_response: if s.limits == 0 {
                MatrixStack {
                    lines: m.lines() as u32,
                    rows: 0,
                    cols: s.drives as u32,
                    data: Vec::new(),
                }
            } else {
                stack(&m.limit_response)
            },
            coherence: m.coherence.clone(),
            limit_coherence: m.limit_coherence.clone(),
            trusted: m.trusted.clone(),
            coherence_floor: m.coherence_floor.unwrap_or(f64::NAN),
            condition: m.condition.clone(),
        },
        identification_level_db: s.identification_level_db.unwrap_or(f64::NAN),
        weights: s.weights.clone(),
        limit_bounds: s
            .limit_bounds
            .iter()
            .map(|b| LimitBound {
                peak: b.peak,
                running_rms: b.running_rms,
                rms_window_s: b.rms_window_s,
            })
            .collect(),
        tolerance: TwrTolerance {
            gate_pct: s.tolerance.gate_pct.clone(),
            envelope_alarm_frac: s.tolerance.envelope_alarm_frac,
            envelope_abort_frac: s.tolerance.envelope_abort_frac,
        },
        ladder_db: s.ladder_db.clone(),
        segmenting: s.segmenting.map(|g| Segmenting {
            segment_len: g.segment_len as u32,
            overlap: g.overlap as u32,
            count: g.count as u32,
        }),
    }
}

/// One call's core inputs as the law world carries them.
pub fn host_inputs(i: &PlayInputs<'_>) -> MimoTwrInputs {
    MimoTwrInputs {
        play_index: i.play_index,
        rung_db: i.rung_db,
        plays_at_rung: i.plays_at_rung,
        kind: match i.kind {
            PlayKind::Seed => HostKind::Seed,
            PlayKind::Play => HostKind::Play,
            PlayKind::Repeat => HostKind::Repeat,
        },
        segment_index: i.segment_index as u32,
        reference: i.reference.to_vec(),
        response: i.response.to_vec(),
        limits: i.limits.to_vec(),
        drive_in_force: i.drive_in_force.to_vec(),
        limited: i.limited,
        verdict: i.verdict.map(|v| PlayVerdict {
            passed: v.passed,
            global_rms_error_pct: v.global_rms_error_pct,
            controls: v
                .controls
                .iter()
                .map(|c| ControlVerdict {
                    passed: c.passed,
                    rms_error_pct: c.rms_error_pct,
                    peak_error_pct: c.peak_error_pct,
                    spectral_error_db: c.spectral_error_db,
                })
                .collect(),
        }),
    }
}

/// Parameter values as a JSON object by key, for the run record.
pub fn params_json(params: &[Param]) -> serde_json::Value {
    let mut m = serde_json::Map::new();
    for p in params {
        let v = match &p.value {
            ParamValue::Number(x) => serde_json::json!(x),
            ParamValue::Integer(x) => serde_json::json!(x),
            ParamValue::Toggle(x) => serde_json::json!(x),
            ParamValue::Choice(x) => serde_json::json!(x),
            ParamValue::PerChannel(x) => serde_json::json!(x),
            ParamValue::Curve(c) => serde_json::json!(c
                .iter()
                .map(|b| [b.frequency_hz, b.value])
                .collect::<Vec<_>>()),
        };
        m.insert(p.key.clone(), v);
    }
    serde_json::Value::Object(m)
}

/// A MIMO TWR law file built for one run, as the core's [`MimoTwrLaw`].
///
/// Every call carries the run's call budget as the host's deadline. A call
/// that traps, runs past its budget or breaches the memory cap leaves the
/// instance unusable; every later call reports that same first fault.
pub struct WasmTwrMimoLaw {
    instance: TwrMimoLawInstance,
    budget: Duration,
    first_fault: Option<LawFault>,
    name: String,
}

impl WasmTwrMimoLaw {
    /// The law `instance`, called with `budget` as every call's deadline.
    pub fn new(instance: TwrMimoLawInstance, budget: Duration) -> Self {
        let name = instance.identity().name.clone();
        WasmTwrMimoLaw {
            instance,
            budget,
            first_fault: None,
            name,
        }
    }

    /// The contained instance (its guest output, its parameters, its
    /// memory).
    pub fn instance(&self) -> &TwrMimoLawInstance {
        &self.instance
    }

    fn answer(
        &mut self,
        r: Result<MimoTwrOutputs, LawError>,
        out: &mut PlayOutputs,
    ) -> Result<(), LawFault> {
        let o = match r {
            Ok(o) => o,
            Err(e) => {
                let f = twr_mimo_law_fault(&e);
                if e.poisons() {
                    self.first_fault = Some(f.clone());
                }
                return Err(f);
            }
        };
        let drives = (self.instance.setup().drives as usize).max(1);
        if let Some(rule) = drive_len_rule(o.drive.len(), drives, out.drive.len() / drives) {
            return Err(LawFault::BadOutput(rule));
        }
        out.drive.copy_from_slice(&o.drive);
        out.fault = o.fault;
        out.values = o
            .values
            .into_iter()
            .map(|v| LawValue {
                key: v.key,
                value: v.value,
            })
            .collect();
        out.model_report = o.model_report.map(|r| {
            r.into_iter()
                .map(|c| ModelChange {
                    line: c.line as usize,
                    relative_change: c.relative_change,
                })
                .collect()
        });
        Ok(())
    }
}

impl MimoTwrLaw for WasmTwrMimoLaw {
    fn name(&self) -> &str {
        &self.name
    }

    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        if let Some(f) = &self.first_fault {
            return Err(f.clone());
        }
        let r = self.instance.seed(&host_inputs(inputs), self.budget);
        self.answer(r, out)
    }

    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        if let Some(f) = &self.first_fault {
            return Err(f.clone());
        }
        let r = self.instance.iterate(&host_inputs(inputs), self.budget);
        self.answer(r, out)
    }
}

/// Builds a MIMO TWR law file for each run, with its parameter values, the
/// budget of every call and the longer budget of its constructor.
#[derive(Clone)]
pub struct WasmTwrMimoLawFactory {
    law: LoadedTwrMimoLaw,
    params: Vec<Param>,
    budget: Duration,
    build_budget: Duration,
}

impl WasmTwrMimoLawFactory {
    /// The law file `law` with `params` (checked against its manifest when a
    /// run is built) and `budget` as the deadline of every call; the
    /// constructor has [`DEFAULT_BUILD_BUDGET_S`], or `budget` when that is
    /// longer.
    pub fn new(law: LoadedTwrMimoLaw, params: Vec<Param>, budget: Duration) -> Self {
        WasmTwrMimoLawFactory {
            law,
            params,
            build_budget: budget.max(Duration::from_secs_f64(DEFAULT_BUILD_BUDGET_S)),
            budget,
        }
    }

    /// The deadline of the constructor.
    pub fn with_build_budget(mut self, build_budget: Duration) -> Self {
        self.build_budget = build_budget;
        self
    }

    /// The loaded law file.
    pub fn law(&self) -> &LoadedTwrMimoLaw {
        &self.law
    }

    /// Build the law for `setup` as the concrete adapter (its instance's
    /// memory and guest output readable).
    pub fn build_file(&self, setup: &Setup) -> Result<WasmTwrMimoLaw, LawFault> {
        let instance = self
            .law
            .instantiate(&host_setup(setup), &self.params, self.build_budget)
            .map_err(|e| twr_mimo_law_fault(&e))?;
        Ok(WasmTwrMimoLaw::new(instance, self.budget))
    }
}

impl MimoTwrLawFactory for WasmTwrMimoLawFactory {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        hertzforge_mimo_twr::check_law_accepts(&self.manifest(), setup, LawKind::LawFile)
            .map_err(|e| LawFault::Failed(e.to_string()))?;
        Ok(Box::new(self.build_file(setup)?))
    }

    fn describe(&self) -> LawDescriptor {
        let id = self.law.identity();
        LawDescriptor {
            id: id.sha256.clone(),
            name: id.name.clone(),
            version: id.version.clone(),
            sha256: Some(id.sha256.clone()),
            // Every declared parameter, the defaults filled in.
            params: params_json(
                &self
                    .law
                    .resolve_params(&self.params, 1)
                    .unwrap_or_else(|_| self.params.clone()),
            ),
        }
    }

    fn manifest(&self) -> LawManifest {
        let m = self.law.manifest();
        LawManifest {
            shapes: m.shapes.iter().map(|s| core_shape(*s)).collect(),
            changes_model: m.changes_model,
            max_record_len: m.max_record_len,
            segmented: m.segmented,
            values: m.law.diagnostics.iter().map(|d| d.key.clone()).collect(),
        }
    }

    fn kind(&self) -> LawKind {
        LawKind::LawFile
    }

    fn call_deadline_s(&self) -> Option<f64> {
        Some(self.budget.as_secs_f64())
    }
}
