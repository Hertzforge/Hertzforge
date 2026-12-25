//! Which gauge a change is blamed on. A check calls a change one gauge's when no other gauge
//! reads over the lower gate, and a whole article that drifts slowly takes one gauge over it
//! first. A gauge is named only when its change stands apart from what the others did.

use crate::check::{check as compare, Check, CheckError, CheckInput};
use crate::header::Gates;
use crate::ledger::{Pattern, Verdict};

/// How many times the change of every other gauge a gauge's own must be, to be named for it.
pub const APART: f64 = 2.0;

/// [`crate::check::check`], with a gauge named only when its worst band changed [`APART`]
/// times as much as any other gauge's that changed beyond its noise. Otherwise the change is
/// sorted as one the gauges share, and the reading stands by the ordinary gates.
pub fn check(input: &CheckInput<'_>) -> Result<Check, CheckError> {
    let found = compare(input)?;
    if !found.alarms.one_gauge {
        return Ok(found);
    }
    let own = found.gauges.iter().filter(|g| g.is_change);
    let own = own.filter_map(|g| Some(g.worst.as_ref()?.value));
    let lower = own.fold(0.0, f64::max) / APART;
    if !(lower > 0.0 && lower < input.gates.current_below) {
        // Every other gauge is under the lower gate, and so under that share of this one.
        return Ok(found);
    }
    let gates = Gates {
        current_below: lower,
        ..input.gates
    };
    let shared = compare(&CheckInput { gates, ..*input })?;
    if shared.alarms.one_gauge {
        return Ok(found);
    }
    // What the gauges share may be a gain on the drives, which is a fault of the setup.
    let (verdict, if_same) = if shared.alarms.common_gain {
        (shared.verdict, Verdict::NotJudgedSetup)
    } else {
        (found.verdict, found.if_same)
    };
    let not_judged = |p: Pattern| p == Pattern::GaugeNotJudged;
    let mut sorting = shared.sorting;
    sorting.retain(|f| !not_judged(f.pattern));
    sorting.extend(found.sorting.into_iter().filter(|f| not_judged(f.pattern)));
    let mut alarms = found.alarms;
    alarms.one_gauge = false;
    alarms.common_gain = shared.alarms.common_gain;
    Ok(Check {
        verdict,
        if_same,
        alarms,
        sorting,
        extent: shared.extent,
        ..found
    })
}
