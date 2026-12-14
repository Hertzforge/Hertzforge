//! MIMO TWR law files: the `twr-mimo` world (`wit/control-law/twr-mimo.wit`).
//!
//! A MIMO TWR law is called between plays: once before the first play
//! (`seed`) and once after each played, measured and judged play (`iterate`).
//! When the record is split each is one call per segment, in index order, on
//! the same instance; every call carries its own span of the records. It
//! returns one record per drive over the call's span, at full level, its own
//! fault judgement, up to [`MAX_TWR_MIMO_VALUES`] declared values and
//! optionally the lines on which it moved its model.
//!
//! The host checks what it hands a law ([`validate_twr_mimo_setup`],
//! [`validate_twr_mimo_inputs`]), that the law accepts the setup
//! ([`check_twr_mimo_accepts`]: its shape, its record length, a split record,
//! the per-call cap) and what the law returns
//! ([`validate_twr_mimo_outputs`]): the drive count, each record's length,
//! finite values, the declared values and the model report, each refusal named
//! by a [`TwrMimoOutputRule`]. Every protection of the drive (each drive's
//! ceiling, the growth caps, the first-drive bound, the envelope) belongs to
//! the controller; [`drive_over_ceiling`] names a drive over its ceiling for
//! it, and the host passes such a drive through.
//!
//! The types are the world's own records, as the bindings generate them; the
//! controller's adapter copies them field for field.

use crate::convert;
use crate::error::{LawError, TwrMimoOutputRule};
use crate::host::LawHost;
use crate::sandbox::{HostState, Sandbox};
use crate::shock_mimo::CeilingExcess;
use crate::ticker::Ticker;
use crate::types::{GuestOutput, LawIdentity, Manifest, Param};
use crate::validate;
use std::collections::HashSet;
use std::sync::Arc;
use std::time::Duration;
use wasmtime::component::ResourceAny;
use wasmtime::Engine;

pub(crate) mod bindings {
    wasmtime::component::bindgen!({
        path: "../../wit/control-law",
        world: "twr-mimo",
        with: {
            "hertzforge:control-law/types": crate::bindings::hertzforge::control_law::types,
        },
    });
}

pub(crate) use bindings::{TwrMimo, TwrMimoPre};

pub use bindings::hertzforge::control_law::mimo_twr_types::{
    Complex, ControlVerdict, LimitBound, MatrixStack, MimoTwrInputs, MimoTwrOutputs, MimoTwrSetup,
    Model, ModelChange, PlayKind, PlayVerdict, Segmenting, TwrShape, TwrTolerance,
};

/// The most values a MIMO TWR law may report on one call.
pub const MAX_TWR_MIMO_VALUES: usize = 8;
/// The most control channels a MIMO TWR law is built for.
pub const MAX_TWR_MIMO_CONTROLS: usize = 24;
/// The most drives a MIMO TWR law commands.
pub const MAX_TWR_MIMO_DRIVES: usize = 12;
/// The most limit channels.
pub const MAX_TWR_MIMO_LIMITS: usize = 8;
/// The longest record, frames.
pub const MAX_TWR_MIMO_RECORD_LEN: usize = 1 << 20;
/// The most samples one call carries: (2 x controls + limit channels + 2 x
/// drives) x the call's frames.
pub const TWR_MIMO_CALL_SAMPLE_CAP: usize = 4_194_304;

/// Samples a frame of a call carries: every control's reference and response,
/// every limit channel, the drive in force and the drive returned.
pub fn twr_mimo_frame_samples(controls: usize, limits: usize, drives: usize) -> usize {
    2 * controls + limits + 2 * drives
}

/// What a MIMO TWR law file says about itself: the manifest every law has,
/// the shapes it accepts, whether it changes its model, the longest record it
/// accepts and whether it accepts a segmented call.
#[derive(Debug, Clone, PartialEq)]
pub struct TwrMimoManifest {
    /// Name, version, author, summary, parameters and values.
    pub law: Manifest,
    /// The shapes the law accepts, at least one, each once.
    pub shapes: Vec<TwrShape>,
    /// Whether the law changes its model as the run goes.
    pub changes_model: bool,
    /// The longest record the law accepts, frames.
    pub max_record_len: usize,
    /// Whether the law accepts a record split into segments.
    pub segmented: bool,
}

/// The stable name of a shape: `square`, `more_controls_than_drives` or
/// `fewer_controls_than_drives`.
pub fn twr_shape_name(s: TwrShape) -> &'static str {
    match s {
        TwrShape::Square => "square",
        TwrShape::MoreControlsThanDrives => "more_controls_than_drives",
        TwrShape::FewerControlsThanDrives => "fewer_controls_than_drives",
    }
}

/// The shape of `controls x drives`.
pub fn twr_shape_of(controls: usize, drives: usize) -> TwrShape {
    match controls.cmp(&drives) {
        std::cmp::Ordering::Equal => TwrShape::Square,
        std::cmp::Ordering::Greater => TwrShape::MoreControlsThanDrives,
        std::cmp::Ordering::Less => TwrShape::FewerControlsThanDrives,
    }
}

fn setup_err(msg: impl Into<String>) -> LawError {
    LawError::SetupInvalid(msg.into())
}

fn finite(name: &str, v: &[f64]) -> Result<(), LawError> {
    match v.iter().position(|x| !x.is_finite()) {
        Some(i) => Err(setup_err(format!("{name}[{i}] is not a finite number"))),
        None => Ok(()),
    }
}

fn want_len(name: &str, got: usize, want: usize) -> Result<(), LawError> {
    if got == want {
        Ok(())
    } else {
        Err(setup_err(format!(
            "{name} has {got} values; {want} are needed"
        )))
    }
}

fn positive(x: f64) -> bool {
    x.is_finite() && x > 0.0
}

fn want_stack(
    name: &str,
    m: &MatrixStack,
    lines: usize,
    rows: usize,
    cols: usize,
) -> Result<(), LawError> {
    if (m.lines as usize, m.rows as usize, m.cols as usize) != (lines, rows, cols) {
        return Err(setup_err(format!(
            "{name} is {} lines of {} by {}; {lines} lines of {rows} by {cols} are needed",
            m.lines, m.rows, m.cols
        )));
    }
    want_len(name, m.data.len(), lines * rows * cols)?;
    if m.data
        .iter()
        .any(|c| !(c.re.is_finite() && c.im.is_finite()))
    {
        return Err(setup_err(format!(
            "{name} holds a value that is not finite"
        )));
    }
    Ok(())
}

/// The frames one call covers: a segment's, or the record's.
pub fn twr_mimo_call_len(s: &MimoTwrSetup) -> usize {
    s.segmenting
        .map(|g| g.segment_len as usize)
        .unwrap_or(s.record_len as usize)
}

/// The calls one seed or iterate is made in: 1 when the record is not split.
pub fn twr_mimo_segment_count(s: &MimoTwrSetup) -> usize {
    s.segmenting.map(|g| g.count as usize).unwrap_or(1)
}

/// Check a setup: the sizes inside the limits, a power-of-two record, a
/// section inside it, a band inside the Nyquist frequency, the shape of the
/// sizes, one positive ceiling per drive, a model of the sizes stated, one
/// weight per control (some above 0), one bound per limit channel, one gate
/// per control, an ascending ladder ending at 0, and a split that covers the
/// record with half-overlapped power-of-two segments. Every number must be
/// finite (the identification level aside, which is not finite when it was
/// not measured).
pub fn validate_twr_mimo_setup(s: &MimoTwrSetup) -> Result<(), LawError> {
    let (nc, nd, nl) = (s.controls as usize, s.drives as usize, s.limits as usize);
    if nc == 0 || nc > MAX_TWR_MIMO_CONTROLS || nd == 0 || nd > MAX_TWR_MIMO_DRIVES {
        return Err(setup_err(format!(
            "{nc} controls and {nd} drives; 1 to {MAX_TWR_MIMO_CONTROLS} and 1 to \
             {MAX_TWR_MIMO_DRIVES} are accepted"
        )));
    }
    if nl > MAX_TWR_MIMO_LIMITS {
        return Err(setup_err(format!(
            "{nl} limit channels; at most {MAX_TWR_MIMO_LIMITS} are accepted"
        )));
    }
    if !positive(s.fs_hz) {
        return Err(setup_err("the sample rate is not a number above 0"));
    }
    let n = s.record_len as usize;
    if n < 4 || !n.is_power_of_two() || n > MAX_TWR_MIMO_RECORD_LEN {
        return Err(setup_err(format!(
            "the record is {n} frames; a power of two from 4 to {MAX_TWR_MIMO_RECORD_LEN} is \
             needed"
        )));
    }
    if s.section_len == 0 || (s.section_start as usize + s.section_len as usize) > n {
        return Err(setup_err(format!(
            "the section starts at {} for {} frames in a record of {n}",
            s.section_start, s.section_len
        )));
    }
    let nyquist = s.fs_hz / 2.0;
    if !(s.band_lo_hz.is_finite()
        && s.band_hi_hz.is_finite()
        && s.band_lo_hz >= 0.0
        && s.band_lo_hz < s.band_hi_hz
        && s.band_hi_hz <= nyquist)
    {
        return Err(setup_err(format!(
            "the band {} to {} Hz is not inside 0 to {nyquist} Hz, low under high",
            s.band_lo_hz, s.band_hi_hz
        )));
    }
    if s.shape != twr_shape_of(nc, nd) {
        return Err(setup_err(format!(
            "the shape is {}; {nc} controls and {nd} drives are {}",
            twr_shape_name(s.shape),
            twr_shape_name(twr_shape_of(nc, nd))
        )));
    }
    want_len("the drive ceilings", s.drive_ceiling_v.len(), nd)?;
    if !s.drive_ceiling_v.iter().all(|v| positive(*v)) {
        return Err(setup_err("a drive ceiling is not a number above 0"));
    }
    let m = &s.model;
    let lines = m.lines as usize;
    if !positive(m.grid_df_hz) || lines < 2 {
        return Err(setup_err(format!(
            "the model's grid is {lines} lines at {} Hz; at least 2 lines at a spacing above 0 \
             are needed",
            m.grid_df_hz
        )));
    }
    want_stack("the model's response", &m.response, lines, nc, nd)?;
    want_stack(
        "the limit channels' response",
        &m.limit_response,
        lines,
        nl,
        nd,
    )?;
    want_len("the coherence", m.coherence.len(), nc * lines)?;
    finite("the coherence", &m.coherence)?;
    want_len("the limit coherence", m.limit_coherence.len(), nl * lines)?;
    finite("the limit coherence", &m.limit_coherence)?;
    want_len("the trust mask", m.trusted.len(), nc * lines)?;
    if !(m.coherence_floor.is_nan() || (0.0..=1.0).contains(&m.coherence_floor)) {
        return Err(setup_err(
            "the coherence floor is not between 0 and 1 (or not a number, when not stated)",
        ));
    }
    want_len("the condition numbers", m.condition.len(), lines)?;
    if m.condition.iter().any(|c| c.is_nan() || *c < 1.0) {
        return Err(setup_err("a condition number is under 1 or not a number"));
    }
    want_len("the weights", s.weights.len(), nc)?;
    if !s.weights.iter().all(|w| w.is_finite() && *w >= 0.0) || !s.weights.iter().any(|w| *w > 0.0)
    {
        return Err(setup_err(
            "a weight is not 0 or more, or no control has a weight above 0",
        ));
    }
    want_len("the limit bounds", s.limit_bounds.len(), nl)?;
    for b in &s.limit_bounds {
        if !b.peak.iter().chain(&b.running_rms).all(|x| positive(*x)) || !positive(b.rms_window_s) {
            return Err(setup_err(
                "a limit bound or its rms window is not a number above 0",
            ));
        }
    }
    let t = &s.tolerance;
    want_len("the gates", t.gate_pct.len(), nc)?;
    if !t.gate_pct.iter().all(|g| positive(*g))
        || !positive(t.envelope_alarm_frac)
        || !positive(t.envelope_abort_frac)
        || t.envelope_alarm_frac > t.envelope_abort_frac
    {
        return Err(setup_err(
            "a gate or an envelope band is not above 0, or the alarm is over the abort",
        ));
    }
    finite("the ladder", &s.ladder_db)?;
    if s.ladder_db.last() != Some(&0.0) || s.ladder_db.windows(2).any(|w| w[0] >= w[1]) {
        return Err(setup_err("the ladder is not ascending to 0 dB"));
    }
    if let Some(g) = s.segmenting {
        let (l, o, c) = (g.segment_len as usize, g.overlap as usize, g.count as usize);
        let covers = if c == 1 {
            l == n && o == 0
        } else {
            c >= 2
                && l.is_power_of_two()
                && l >= 4
                && l < n
                && o == l / 2
                && (c - 1) * (l - o) + l == n
        };
        if !covers {
            return Err(setup_err(format!(
                "{c} segments of {l} frames sharing {o} do not cover a record of {n}: \
                 neighbours share half a power-of-two segment and the last ends at the record's \
                 end"
            )));
        }
    }
    Ok(())
}

/// Refuse a run its law, with the reason: a shape the manifest does not
/// accept, a record longer than it accepts, a split record for a law that
/// needs the whole one, or a call over [`TWR_MIMO_CALL_SAMPLE_CAP`].
pub fn check_twr_mimo_accepts(m: &TwrMimoManifest, s: &MimoTwrSetup) -> Result<(), LawError> {
    if !m.shapes.contains(&s.shape) {
        return Err(setup_err(format!(
            "the law accepts {}, not {}",
            m.shapes
                .iter()
                .map(|s| twr_shape_name(*s))
                .collect::<Vec<_>>()
                .join(" and "),
            twr_shape_name(s.shape)
        )));
    }
    if s.record_len as usize > m.max_record_len {
        return Err(setup_err(format!(
            "the record is {} frames; the law accepts at most {}",
            s.record_len, m.max_record_len
        )));
    }
    let count = twr_mimo_segment_count(s);
    if count > 1 && !m.segmented {
        return Err(setup_err(format!(
            "the record is split into {count} segments; the law needs the whole record in one \
             call"
        )));
    }
    let per_call =
        twr_mimo_frame_samples(s.controls as usize, s.limits as usize, s.drives as usize)
            .saturating_mul(twr_mimo_call_len(s));
    if per_call > TWR_MIMO_CALL_SAMPLE_CAP {
        return Err(setup_err(format!(
            "one call would carry {per_call} samples; a law file is held to \
             {TWR_MIMO_CALL_SAMPLE_CAP}"
        )));
    }
    Ok(())
}

/// Check one call's inputs against the setup: the segment in range, the
/// reference one record per control of the call's length and finite, a seed
/// with no verdict and no measurement, and after a play one record per
/// control, limit channel and drive, finite, with one verdict per control.
pub fn validate_twr_mimo_inputs(i: &MimoTwrInputs, s: &MimoTwrSetup) -> Result<(), LawError> {
    let bad = |m: String| Err(LawError::InputsInvalid(m));
    let (nc, nd, nl) = (s.controls as usize, s.drives as usize, s.limits as usize);
    let len = twr_mimo_call_len(s);
    let count = twr_mimo_segment_count(s);
    if i.segment_index as usize >= count {
        return bad(format!("segment {} of {count}", i.segment_index));
    }
    if !i.rung_db.is_finite() {
        return bad("the rung is not finite".into());
    }
    if i.reference.len() != nc * len {
        return bad(format!(
            "{} reference samples; {nc} records of {len} are {}",
            i.reference.len(),
            nc * len
        ));
    }
    let seed = i.kind == PlayKind::Seed;
    if seed != i.verdict.is_none() {
        return bad("a seed carries no verdict, and every other call carries one".into());
    }
    if seed {
        if !(i.response.is_empty() && i.limits.is_empty() && i.drive_in_force.is_empty()) {
            return bad("a seed carries no response, limit channels or drive in force".into());
        }
    } else {
        for (name, v, ch) in [
            ("response", &i.response, nc),
            ("limit channel", &i.limits, nl),
            ("drive in force", &i.drive_in_force, nd),
        ] {
            if v.len() != ch * len {
                return bad(format!(
                    "{} {name} samples; {ch} records of {len} are {}",
                    v.len(),
                    ch * len
                ));
            }
        }
    }
    for (name, v) in [
        ("reference", &i.reference),
        ("response", &i.response),
        ("limit channel", &i.limits),
        ("drive in force", &i.drive_in_force),
    ] {
        if let Some(k) = v.iter().position(|x| !x.is_finite()) {
            return bad(format!("{name} sample {k} is not a finite number"));
        }
    }
    if let Some(v) = &i.verdict {
        if v.controls.len() != nc {
            return bad(format!("{} verdicts for {nc} controls", v.controls.len()));
        }
    }
    Ok(())
}

/// Check one call's outputs: one record per drive of the call's length,
/// every sample finite, at most [`MAX_TWR_MIMO_VALUES`] values, each declared,
/// once and finite, and a model report, when given, naming each grid line at
/// most once with a finite change of 0 or more. The first rule broken is
/// named.
pub fn validate_twr_mimo_outputs(
    o: &MimoTwrOutputs,
    s: &MimoTwrSetup,
    manifest: &Manifest,
) -> Result<(), LawError> {
    let bad = |rule, detail: String| Err(LawError::BadTwrMimoOutput { rule, detail });
    let nd = s.drives as usize;
    let len = twr_mimo_call_len(s);
    if o.drive.len() != nd * len {
        return if !o.drive.is_empty() && o.drive.len().is_multiple_of(len) {
            bad(
                TwrMimoOutputRule::WrongDriveCount,
                format!(
                    "{} drive records returned; the run has {nd} drives",
                    o.drive.len() / len
                ),
            )
        } else {
            bad(
                TwrMimoOutputRule::WrongLength,
                format!(
                    "{} drive samples returned; {nd} records of {len} are {} samples",
                    o.drive.len(),
                    nd * len
                ),
            )
        };
    }
    if let Some(k) = o.drive.iter().position(|x| !x.is_finite()) {
        return bad(
            TwrMimoOutputRule::NonFinite,
            format!(
                "drive {} sample {} is not a finite number",
                k / len,
                k % len
            ),
        );
    }
    if o.values.len() > MAX_TWR_MIMO_VALUES {
        return bad(
            TwrMimoOutputRule::TooManyValues,
            format!(
                "{} values reported; at most {MAX_TWR_MIMO_VALUES} are allowed",
                o.values.len()
            ),
        );
    }
    let mut seen = HashSet::new();
    for v in &o.values {
        if !v.value.is_finite() {
            return bad(
                TwrMimoOutputRule::NonFinite,
                format!("the value `{}` is not a finite number", v.key),
            );
        }
        if !manifest.diagnostics.iter().any(|d| d.key == v.key) {
            return bad(
                TwrMimoOutputRule::UndeclaredValue,
                format!("`{}` is not a value the manifest declares", v.key),
            );
        }
        if !seen.insert(v.key.as_str()) {
            return bad(
                TwrMimoOutputRule::RepeatedValue,
                format!("`{}` was reported twice", v.key),
            );
        }
    }
    if let Some(report) = &o.model_report {
        let lines = s.model.lines as usize;
        let mut seen = vec![false; lines];
        for c in report {
            if !c.relative_change.is_finite() {
                return bad(
                    TwrMimoOutputRule::NonFinite,
                    format!("the model change on line {} is not a finite number", c.line),
                );
            }
            let l = c.line as usize;
            if l >= lines || seen[l] || c.relative_change < 0.0 {
                return bad(
                    TwrMimoOutputRule::BadModelReport,
                    format!(
                        "the model report names line {} (the grid has {lines}) with a change of \
                         {}; each line on the grid at most once, a change of 0 or more",
                        c.line, c.relative_change
                    ),
                );
            }
            seen[l] = true;
        }
    }
    Ok(())
}

/// The first drive of checked outputs whose peak is over its ceiling. The
/// host does not refuse such a drive: a law's drive is a request, and the
/// controller refuses it as a miss. This names it for the controller and the
/// record (`over_ceiling`).
pub fn drive_over_ceiling(o: &MimoTwrOutputs, s: &MimoTwrSetup) -> Option<CeilingExcess> {
    let len = twr_mimo_call_len(s);
    if len == 0 {
        return None;
    }
    o.drive
        .chunks(len)
        .zip(&s.drive_ceiling_v)
        .enumerate()
        .find_map(|(drive, (rec, &ceiling_v))| {
            let peak_v = rec.iter().fold(0.0f64, |a, x| a.max(x.abs()));
            (peak_v > ceiling_v).then_some(CeilingExcess {
                drive,
                peak_v,
                ceiling_v,
            })
        })
}

/// Check a MIMO TWR manifest: the rules every manifest follows, at most
/// [`MAX_TWR_MIMO_VALUES`] values, at least one shape, each once, and a
/// longest record of at least 4 frames.
pub fn validate_twr_mimo_manifest(m: &TwrMimoManifest) -> Result<(), LawError> {
    validate::validate_manifest(&m.law)?;
    if m.law.diagnostics.len() > MAX_TWR_MIMO_VALUES {
        return Err(LawError::ManifestInvalid(format!(
            "{} values declared; a MIMO TWR law reports at most {MAX_TWR_MIMO_VALUES}",
            m.law.diagnostics.len()
        )));
    }
    if m.shapes.is_empty() {
        return Err(LawError::ManifestInvalid(
            "the law accepts no shape; it must accept at least one".into(),
        ));
    }
    if m.shapes
        .iter()
        .enumerate()
        .any(|(i, k)| m.shapes[..i].contains(k))
    {
        return Err(LawError::ManifestInvalid("a shape is listed twice".into()));
    }
    if m.max_record_len < 4 {
        return Err(LawError::ManifestInvalid(format!(
            "the longest record is {} frames; at least 4 are needed",
            m.max_record_len
        )));
    }
    Ok(())
}

/// A compiled MIMO TWR law with a checked manifest. Cheap to instantiate as
/// often as needed; each instance has its own memory and state.
#[derive(Clone)]
pub struct LoadedTwrMimoLaw {
    identity: LawIdentity,
    manifest: TwrMimoManifest,
    pre: TwrMimoPre<HostState>,
    engine: Engine,
    memory_limit_bytes: usize,
    capture_bytes: usize,
    ticker: Arc<Ticker>,
}

impl LoadedTwrMimoLaw {
    /// Read and check the manifest of a law linked against `host`'s sandbox.
    pub(crate) fn read(
        host: &LawHost,
        sha256: String,
        pre: TwrMimoPre<HostState>,
    ) -> Result<Self, LawError> {
        let mut sb = host.sandbox();
        let _active = host.ticker.active();
        sb.arm(host.config.describe_budget);
        let bindings = pre
            .instantiate(&mut sb.store)
            .map_err(|e| sb.classify(&e))?;
        let m = bindings
            .call_describe(&mut sb.store)
            .map_err(|e| sb.classify(&e))?;
        let manifest = TwrMimoManifest {
            law: convert::manifest(m.law),
            shapes: m.shapes,
            changes_model: m.changes_model,
            max_record_len: m.max_record_len as usize,
            segmented: m.segmented,
        };
        validate_twr_mimo_manifest(&manifest)?;
        Ok(LoadedTwrMimoLaw {
            identity: LawIdentity {
                name: manifest.law.name.clone(),
                version: manifest.law.version.clone(),
                author: manifest.law.author.clone(),
                sha256,
            },
            manifest,
            pre,
            engine: host.engine.clone(),
            memory_limit_bytes: host.config.memory_limit_bytes,
            capture_bytes: host.config.capture_bytes,
            ticker: Arc::clone(&host.ticker),
        })
    }

    /// Name, version, author and file hash.
    pub fn identity(&self) -> &LawIdentity {
        &self.identity
    }

    /// The law's checked manifest.
    pub fn manifest(&self) -> &TwrMimoManifest {
        &self.manifest
    }

    /// Check `supplied` parameter values against the manifest and complete
    /// them with defaults, for a run of `controls` control channels.
    pub fn resolve_params(
        &self,
        supplied: &[Param],
        controls: usize,
    ) -> Result<Vec<Param>, LawError> {
        validate::resolve_params(&self.manifest.law, supplied, controls)
    }

    /// Build the law for a run: check the setup, that the law accepts it and
    /// the parameter values; instantiate the law in a fresh sandbox and call
    /// its constructor, all within `budget`. The setup is sent once.
    pub fn instantiate(
        &self,
        setup: &MimoTwrSetup,
        params: &[Param],
        budget: Duration,
    ) -> Result<TwrMimoLawInstance, LawError> {
        validate_twr_mimo_setup(setup)?;
        check_twr_mimo_accepts(&self.manifest, setup)?;
        let params = self.resolve_params(params, setup.controls as usize)?;
        let wit_params = convert::params(&params);
        let mut sb = Sandbox::new(&self.engine, self.memory_limit_bytes, self.capture_bytes);
        let ticker = Arc::clone(&self.ticker);
        let _active = ticker.active();
        sb.arm(budget);
        let bindings = self
            .pre
            .instantiate(&mut sb.store)
            .map_err(|e| sb.classify(&e))?;
        let law = bindings
            .hertzforge_control_law_twr_mimo_law()
            .law()
            .call_constructor(&mut sb.store, setup, &wit_params)
            .map_err(|e| sb.classify(&e))?
            .map_err(LawError::Law)?;
        Ok(TwrMimoLawInstance {
            identity: self.identity.clone(),
            manifest: self.manifest.clone(),
            params,
            setup: setup.clone(),
            sandbox: sb,
            bindings,
            law,
            ticker,
            poisoned: None,
        })
    }
}

/// One MIMO TWR law built for one run, with its own sandbox. Every call takes
/// a wall-clock budget; a call that traps, runs past its budget or exceeds
/// the memory cap leaves the instance unusable ([`LawError::Poisoned`] from
/// then on).
pub struct TwrMimoLawInstance {
    identity: LawIdentity,
    manifest: TwrMimoManifest,
    params: Vec<Param>,
    setup: MimoTwrSetup,
    sandbox: Sandbox,
    bindings: TwrMimo,
    law: ResourceAny,
    ticker: Arc<Ticker>,
    poisoned: Option<String>,
}

impl TwrMimoLawInstance {
    /// Which law this is.
    pub fn identity(&self) -> &LawIdentity {
        &self.identity
    }

    /// The law's manifest.
    pub fn manifest(&self) -> &TwrMimoManifest {
        &self.manifest
    }

    /// The complete parameter values the law was built with, in manifest
    /// order (for the run record).
    pub fn params(&self) -> &[Param] {
        &self.params
    }

    /// The setup the law was built for.
    pub fn setup(&self) -> &MimoTwrSetup {
        &self.setup
    }

    /// Whether an earlier failure left this instance unusable.
    pub fn is_poisoned(&self) -> bool {
        self.poisoned.is_some()
    }

    /// The kept tail of what the law wrote to stdout and stderr.
    pub fn guest_output(&self) -> GuestOutput {
        self.sandbox.output()
    }

    /// The linear memory the law holds, bytes: the most it has held since
    /// it was instantiated, since a memory only grows. The cap is the host's
    /// `memory_limit_bytes`.
    pub fn memory_bytes(&self) -> usize {
        self.sandbox.memory_bytes()
    }

    /// The first drive (one call per segment when the record is split).
    pub fn seed(
        &mut self,
        inputs: &MimoTwrInputs,
        budget: Duration,
    ) -> Result<MimoTwrOutputs, LawError> {
        if inputs.kind != PlayKind::Seed {
            return Err(LawError::InputsInvalid(
                "a seed's inputs are of the seed kind".into(),
            ));
        }
        self.call(true, inputs, budget)
    }

    /// The next drive, after a play was played, measured and judged (one
    /// call per segment when the record is split).
    pub fn iterate(
        &mut self,
        inputs: &MimoTwrInputs,
        budget: Duration,
    ) -> Result<MimoTwrOutputs, LawError> {
        if inputs.kind == PlayKind::Seed {
            return Err(LawError::InputsInvalid(
                "an iterate's inputs follow a play".into(),
            ));
        }
        self.call(false, inputs, budget)
    }

    fn call(
        &mut self,
        seed: bool,
        inputs: &MimoTwrInputs,
        budget: Duration,
    ) -> Result<MimoTwrOutputs, LawError> {
        if let Some(first) = &self.poisoned {
            return Err(LawError::Poisoned(first.clone()));
        }
        validate_twr_mimo_inputs(inputs, &self.setup)?;
        let ticker = Arc::clone(&self.ticker);
        let _active = ticker.active();
        self.sandbox.arm(budget);
        let guest = self.bindings.hertzforge_control_law_twr_mimo_law().law();
        let r = if seed {
            guest.call_seed(&mut self.sandbox.store, self.law, inputs)
        } else {
            guest.call_iterate(&mut self.sandbox.store, self.law, inputs)
        };
        let out = match r {
            Ok(out) => out.map_err(LawError::Law)?,
            Err(e) => {
                let err = self.sandbox.classify(&e);
                self.poisoned = Some(err.to_string());
                return Err(err);
            }
        };
        validate_twr_mimo_outputs(&out, &self.setup, &self.manifest.law)?;
        Ok(out)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn manifest(segmented: bool, max_record_len: usize) -> TwrMimoManifest {
        TwrMimoManifest {
            law: Manifest {
                name: "m".into(),
                version: "0.1.0".into(),
                author: String::new(),
                summary: String::new(),
                params: Vec::new(),
                diagnostics: Vec::new(),
            },
            shapes: vec![TwrShape::Square, TwrShape::MoreControlsThanDrives],
            changes_model: false,
            max_record_len,
            segmented,
        }
    }

    fn setup(n: u32, l: u32, d: u32, record_len: u32, segment_len: Option<u32>) -> MimoTwrSetup {
        let lines = 2u32;
        let stack = |rows: u32| MatrixStack {
            lines,
            rows,
            cols: d,
            data: vec![Complex { re: 1.0, im: 0.0 }; (lines * rows * d) as usize],
        };
        MimoTwrSetup {
            controls: n,
            drives: d,
            limits: l,
            fs_hz: 8192.0,
            record_len,
            section_start: 0,
            section_len: record_len,
            shape: twr_shape_of(n as usize, d as usize),
            band_lo_hz: 10.0,
            band_hi_hz: 2000.0,
            drive_ceiling_v: vec![1.0; d as usize],
            model: Model {
                grid_df_hz: 4096.0,
                lines,
                response: stack(n),
                limit_response: stack(l),
                coherence: vec![1.0; (n * lines) as usize],
                limit_coherence: vec![1.0; (l * lines) as usize],
                trusted: vec![true; (n * lines) as usize],
                coherence_floor: f64::NAN,
                condition: vec![1.0; lines as usize],
            },
            identification_level_db: f64::NAN,
            weights: vec![1.0; n as usize],
            limit_bounds: vec![
                LimitBound {
                    peak: None,
                    running_rms: Some(1.0),
                    rms_window_s: 0.1,
                };
                l as usize
            ],
            tolerance: TwrTolerance {
                gate_pct: vec![10.0; n as usize],
                envelope_alarm_frac: 0.2,
                envelope_abort_frac: 0.4,
            },
            ladder_db: vec![-6.0, 0.0],
            segmenting: segment_len.map(|s| Segmenting {
                segment_len: s,
                overlap: s / 2,
                count: 2 * record_len / s - 1,
            }),
        }
    }

    #[test]
    fn mimo_twr_a_law_that_needs_the_whole_record_is_refused_a_split_one() {
        // 24 x 8 x 12 at 1 048 576 frames: 80 samples a frame, so 32 768-frame
        // segments (65 536 would carry 5 242 880), 63 of them.
        let split = setup(24, 8, 12, 1 << 20, Some(32_768));
        validate_twr_mimo_setup(&split).unwrap();
        assert_eq!(twr_mimo_frame_samples(24, 8, 12) * 32_768, 2_621_440);
        let why = check_twr_mimo_accepts(&manifest(false, 1 << 20), &split)
            .unwrap_err()
            .to_string();
        assert!(why.contains("needs the whole record"), "{why}");
        check_twr_mimo_accepts(&manifest(true, 1 << 20), &split).unwrap();
    }

    #[test]
    fn mimo_twr_a_call_over_the_cap_and_a_record_too_long_are_refused() {
        let whole = setup(24, 8, 12, 1 << 20, None);
        let why = check_twr_mimo_accepts(&manifest(true, 1 << 20), &whole)
            .unwrap_err()
            .to_string();
        assert!(why.contains("4194304"), "{why}");
        let s = setup(2, 0, 2, 1 << 16, None);
        let why = check_twr_mimo_accepts(&manifest(true, 1 << 15), &s)
            .unwrap_err()
            .to_string();
        assert!(why.contains("at most 32768"), "{why}");
        assert!(check_twr_mimo_accepts(&manifest(false, 1 << 16), &s).is_ok());
    }

    #[test]
    fn mimo_twr_a_manifest_needs_a_shape_once() {
        let mut m = manifest(true, 1 << 20);
        validate_twr_mimo_manifest(&m).unwrap();
        m.shapes.push(TwrShape::Square);
        assert!(validate_twr_mimo_manifest(&m).is_err());
        m.shapes.truncate(1);
        let why = check_twr_mimo_accepts(&m, &setup(3, 0, 2, 64, None))
            .unwrap_err()
            .to_string();
        assert!(
            why.contains("accepts square, not more_controls_than_drives"),
            "{why}"
        );
        m.shapes.clear();
        assert!(validate_twr_mimo_manifest(&m).is_err());
    }
}
