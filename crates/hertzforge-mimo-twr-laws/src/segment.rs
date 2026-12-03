//! One seed or iterate of the whole record, as the core asks it of any law.
//!
//! When the setup splits the record ([`Setup::segmenting`]), the reference,
//! the responses, the limit channels and the drive in force are cut by the
//! law math's [`SegmentPlan`] (a segment is the records' frames under it, not
//! windowed), the law is called once per segment with that segment's index,
//! in index order, and the drives it returns are joined by the plan's
//! cross-fade, whose windows sum to one, keeping the setup's band
//! (`SegmentPlan::join_in_band`): the joined drive carries nothing outside
//! the band, and nothing at DC, on the record's own lines, as a whole-record
//! call of a built-in law leaves them. Each segment's answer is checked on
//! its own ([`check_outputs`]). A fault in any segment is a miss for the
//! whole call: no drive is joined and the core holds the drive in force for
//! the whole record. When the setup does not split the record the law is
//! called once with the whole record, the one-segment case of the same
//! contract.
//!
//! A built-in law and a law file go through this same function, so a
//! built-in law runs through the same split whenever its law-file form
//! would, and the two give the same drive.

use hertzforge_mimo_twr::{
    check_outputs, LawFault, MimoTwrLaw, PlayInputs, PlayKind, PlayOutputs, Setup,
};
use hertzforge_mimo_twr_law_math::segment::SegmentPlan;
use std::fmt;

/// The answer to a whole-record call.
#[derive(Debug, Clone, PartialEq)]
pub struct WholeAnswer {
    /// The drive over the whole record, one record per drive, joined.
    pub drive: Vec<f64>,
    /// Each segment's own answer, in index order (one when not split): its
    /// drive over the segment, its fault flag, its values and model report.
    pub segments: Vec<PlayOutputs>,
}

/// A whole-record call that was a miss: the segment that faulted and why.
#[derive(Debug, Clone, PartialEq)]
pub struct SegmentMiss {
    /// The segment, from 0 (0 when not split).
    pub segment: usize,
    /// The fault, by the core's name.
    pub fault: LawFault,
}

impl fmt::Display for SegmentMiss {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "segment {}: {}", self.segment, self.fault)
    }
}

impl std::error::Error for SegmentMiss {}

/// The law math's plan of a split setup; `None` when one call covers the
/// whole record.
pub fn plan_of(setup: &Setup) -> Option<SegmentPlan> {
    let g = setup.segmenting.filter(|g| g.count > 1)?;
    SegmentPlan::new(setup.record_len, g.segment_len).ok()
}

fn miss(segment: usize, fault: LawFault) -> SegmentMiss {
    SegmentMiss { segment, fault }
}

fn split(
    plan: &SegmentPlan,
    x: &[f64],
    channels: usize,
    s: usize,
) -> Result<Vec<f64>, SegmentMiss> {
    if channels == 0 || x.is_empty() {
        return Ok(Vec::new());
    }
    plan.split(x, channels, s)
        .map_err(|r| miss(s, LawFault::Failed(format!("the split: {r}"))))
}

fn one_call(
    law: &mut dyn MimoTwrLaw,
    setup: &Setup,
    declared: &[String],
    inputs: &PlayInputs<'_>,
    segment: usize,
) -> Result<PlayOutputs, SegmentMiss> {
    let mut out = PlayOutputs::new(setup.drives, setup.call_len());
    let r = if inputs.kind == PlayKind::Seed {
        law.seed(inputs, &mut out)
    } else {
        law.iterate(inputs, &mut out)
    };
    r.map_err(|f| miss(segment, f))?;
    check_outputs(&out, setup, declared)
        .map_err(|rule| miss(segment, LawFault::BadOutput(rule)))?;
    Ok(out)
}

/// Call `law` for the whole record: `whole` carries the record's reference,
/// responses, limit channels and drive in force (its `segment_index` is not
/// read), and `declared` the value keys the law's manifest declares. When
/// `setup` splits the record the law is called once per segment and the
/// drives joined; otherwise once.
pub fn call_whole(
    law: &mut dyn MimoTwrLaw,
    setup: &Setup,
    declared: &[String],
    whole: &PlayInputs<'_>,
) -> Result<WholeAnswer, SegmentMiss> {
    let Some(plan) = plan_of(setup) else {
        let one = PlayInputs {
            segment_index: 0,
            ..*whole
        };
        let out = one_call(law, setup, declared, &one, 0)?;
        return Ok(WholeAnswer {
            drive: out.drive.clone(),
            segments: vec![out],
        });
    };
    let mut segments = Vec::with_capacity(plan.count());
    for s in 0..plan.count() {
        let reference = split(&plan, whole.reference, setup.controls, s)?;
        let response = split(&plan, whole.response, setup.controls, s)?;
        let limits = split(&plan, whole.limits, setup.limits, s)?;
        let drive_in_force = split(&plan, whole.drive_in_force, setup.drives, s)?;
        let inputs = PlayInputs {
            segment_index: s,
            reference: &reference,
            response: &response,
            limits: &limits,
            drive_in_force: &drive_in_force,
            ..*whole
        };
        segments.push(one_call(law, setup, declared, &inputs, s)?);
    }
    let drives: Vec<Vec<f64>> = segments.iter().map(|o| o.drive.clone()).collect();
    let drive = plan
        .join_in_band(
            &drives,
            setup.drives,
            setup.fs_hz,
            (setup.band_lo_hz, setup.band_hi_hz),
        )
        .map_err(|r| miss(plan.count() - 1, LawFault::Failed(format!("the join: {r}"))))?;
    Ok(WholeAnswer { drive, segments })
}
