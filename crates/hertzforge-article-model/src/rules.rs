//! The rules of the format, in the three sets the format has.
//!
//! - [`schema`] is what `schema/article-model.schema.json` says of values: ranges,
//!   texts, hashes and which members go together. It holds for the versions this
//!   software knows in full and is not asked of a later minor one.
//! - [`structure`] is the rest of what the guide has a reader refuse, at any
//!   version: pointers, lengths, channels, levels and the arrays' values.
//! - [`writer`] is what the guide says a writer does and does not have a reader
//!   check, asked before a model is written.

use crate::blocks;
use crate::header::*;
use crate::json::sha256;
use crate::ledger::Verdict;
use crate::model::{is_newer, BINARY_FILE, CONVENTION, MAGIC};
use crate::response::Known;
use crate::{need, ArticleModel, HermitianStack, ModelError, C64};
use std::collections::HashSet;

type Check = Result<(), ModelError>;

/// How far the drive directions may be from orthonormal, and a writer's from
/// eigenvectors of the drive matrix relative to its largest power.
const DIRECTION_TOLERANCE: f64 = 1e-6;

/// How far a level's stated rms may be from its matrices', as a fraction, and its
/// overall response in dB: a figure rounded to six digits is inside both.
const RMS_TOLERANCE: f64 = 1e-5;
const DB_TOLERANCE: f64 = 1e-4;

// ---------------------------------------------------------------------------
// Values, as the schema has them
// ---------------------------------------------------------------------------

pub(crate) fn text(at: &str, s: &str) -> Check {
    need(!s.trim().is_empty(), || {
        format!("{at} is empty; a member that is not known is left out")
    })
}

pub(crate) fn opt_text(at: &str, s: &Option<String>) -> Check {
    s.as_deref().map_or(Ok(()), |s| text(at, s))
}

pub(crate) fn hash(at: &str, s: &str) -> Check {
    let hex = s.strip_prefix("sha256:").unwrap_or("");
    let ok = hex.len() == 64 && hex.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'));
    need(ok, || {
        format!("{at} is {s:?}, not sha256: and 64 lower-case hex digits")
    })
}

pub(crate) fn opt_hash(at: &str, s: &Option<String>) -> Check {
    s.as_deref().map_or(Ok(()), |s| hash(at, s))
}

pub(crate) fn positive(at: &str, x: f64) -> Check {
    need(x > 0.0, || format!("{at} is {x}; it must be above 0"))
}

pub(crate) fn not_negative(at: &str, x: f64) -> Check {
    need(x >= 0.0, || format!("{at} is {x}; it must be 0 or more"))
}

fn per_gauge(at: &str, values: &PerGauge) -> Check {
    values
        .iter()
        .flatten()
        .try_for_each(|&x| not_negative(at, x))
}

pub(crate) fn counted(at: &str, n: u64) -> Check {
    need(n >= 1, || format!("{at} is {n}; it must be at least 1"))
}

pub(crate) fn distinct<T: std::hash::Hash + Eq + std::fmt::Debug>(at: &str, items: &[T]) -> Check {
    let mut seen = HashSet::new();
    items.iter().try_for_each(|item| {
        need(seen.insert(item), || {
            format!("{at} holds {item:?} more than once")
        })
    })
}

pub(crate) fn time(at: &str, t: &Time) -> Check {
    not_negative(&format!("{at}.unix"), t.unix)
}

pub(crate) fn degree_of_freedom(at: &str, node: Option<u64>, direction: Option<&str>) -> Check {
    need(node.is_some() == direction.is_some(), || {
        format!("{at} states one of node and direction; it states both or neither")
    })?;
    let Some(d) = direction else { return Ok(()) };
    let b = d.strip_prefix('R').unwrap_or(d).as_bytes();
    let ok = matches!(b, [b'X' | b'Y' | b'Z', b'+' | b'-']);
    need(ok, || {
        format!("{at}.direction is {d:?}; it is X+, X-, RX+ and so on")
    })
}

pub(crate) fn reading(at: &str, r: &Reading) -> Check {
    let named = r.method.split_once('/').is_some_and(|(name, version)| {
        name.starts_with(|c: char| c.is_ascii_lowercase())
            && name
                .bytes()
                .all(|b| matches!(b, b'a'..=b'z' | b'0'..=b'9' | b'_'))
            && version.starts_with(|c: char| matches!(c, '1'..='9'))
            && version.bytes().all(|b| b.is_ascii_digit())
    });
    need(named, || {
        format!(
            "{at}.method is {:?}, not a name, a slash and a version",
            r.method
        )
    })?;
    for x in &r.resonances_appeared {
        positive(&format!("{at}.resonances_appeared.f_hz"), x.f_hz)?;
        if let Some(d) = x.damping_ratio {
            positive(&format!("{at}.resonances_appeared.damping_ratio"), d)?;
        }
    }
    for x in &r.resonances_gone {
        if let Some(mode) = x.mode {
            counted(&format!("{at}.resonances_gone.mode"), mode.into())?;
        }
        positive(&format!("{at}.resonances_gone.f_hz"), x.f_hz)?;
    }
    not_negative(&format!("{at}.whole_band_median"), r.whole_band_median)?;
    let worst = &r.worst_third_octave;
    positive(
        &format!("{at}.worst_third_octave.center_hz"),
        worst.center_hz,
    )?;
    not_negative(&format!("{at}.worst_third_octave.value"), worst.value)?;
    for s in &r.resonance_shifts {
        let at = format!("{at}.resonance_shifts");
        counted(&format!("{at}.mode"), s.mode.into())?;
        positive(&format!("{at}.f_before_hz"), s.f_before_hz)?;
        positive(&format!("{at}.f_after_hz"), s.f_after_hz)?;
        for d in s.damping_before.iter().chain(&s.damping_after) {
            positive(&format!("{at}: the damping ratio"), *d)?;
        }
    }
    let share = r.significant_line_fraction;
    need((0.0..=1.0).contains(&share), || {
        format!("{at}.significant_line_fraction is {share}; it is from 0 to 1")
    })?;
    if let Some(worst) = &r.worst_gauge {
        let at = format!("{at}.worst_gauge");
        counted(&format!("{at}.channel"), worst.channel.into())?;
        positive(&format!("{at}.center_hz"), worst.center_hz)?;
        not_negative(&format!("{at}.value"), worst.value)?;
    }
    if let Some(channels) = &r.gauges_not_judged {
        let at = format!("{at}.gauges_not_judged");
        need(!channels.is_empty(), || {
            format!("{at} is empty; it is left out when every gauge was judged")
        })?;
        let mut seen = HashSet::new();
        for &c in channels {
            counted(&at, c.into())?;
            need(seen.insert(c), || format!("{at} names channel {c} twice"))?;
        }
    }
    if let Some(bands) = &r.bands_not_judged {
        let at = format!("{at}.bands_not_judged");
        need(!bands.is_empty(), || {
            format!("{at} is empty; it is left out when every band was judged")
        })?;
        for b in bands {
            positive(&format!("{at}.center_hz"), b.center_hz)?;
            not_negative(&format!("{at}.value"), b.value)?;
            not_negative(&format!("{at}.noise"), b.noise)?;
            need(b.whole || b.gauges.is_some(), || {
                format!("{at}: a band that was judged for all gauges together names the gauges it was not for")
            })?;
            for (what, list) in [("gauges", &b.gauges), ("modes", &b.modes)] {
                need(list.as_ref().is_none_or(|l| !l.is_empty()), || {
                    format!("{at}.{what} is empty; it is left out when there are none")
                })?;
                for &n in list.iter().flatten() {
                    counted(&format!("{at}.{what}"), n.into())?;
                }
            }
        }
    }
    Ok(())
}

pub(crate) fn gates(at: &str, g: &Gates) -> Check {
    positive(&format!("{at}.current_below"), g.current_below)?;
    positive(&format!("{at}.changed_above"), g.changed_above)
}

/// The gates are in order: a rule the schema cannot state.
pub(crate) fn gates_in_order(at: &str, g: &Gates) -> Check {
    need(g.current_below <= g.changed_above, || {
        format!(
            "{at}: current_below ({}) is above changed_above ({})",
            g.current_below, g.changed_above
        )
    })
}

fn survey(at: &str, s: &Survey) -> Check {
    time(&format!("{at}.started"), &s.started)?;
    not_negative(&format!("{at}.time_at_level_s"), s.time_at_level_s)
}

/// The values of a header of a version this software knows in full.
pub(crate) fn schema(h: &Header) -> Check {
    identity(&h.identity)?;
    provenance(&h.provenance)?;
    positive("grid.df_hz", h.grid.df_hz)?;
    positive("grid.sample_rate_hz", h.grid.sample_rate_hz)?;
    let n = h.grid.frame_length;
    need(h.grid.lines >= 2 && n >= 2 && n.is_multiple_of(2), || {
        "grid.lines and grid.frame_length must be at least 2, and frame_length even".into()
    })?;
    text(
        "level_reference.description",
        &h.level_reference.description,
    )?;
    for &x in &h.level_reference.rms {
        positive("level_reference.rms", x)?;
    }
    opt_hash(
        "level_reference.reference_sha256",
        &h.level_reference.reference_sha256,
    )?;
    for (i, l) in h.levels.iter().enumerate() {
        level(&format!("levels[{i}]"), l)?;
    }
    if let Some(limits) = &h.limits {
        for l in &limits.response {
            let at = format!("limits.response, channel {}", l.channel);
            need(l.value.is_some() != l.spectrum.is_some(), || {
                format!("{at}: a limit has a value or a spectrum, one of the two")
            })?;
            l.value.map_or(Ok(()), |x| positive(&at, x))?;
            need(
                l.spectrum.is_none() || l.statistic == LimitStatistic::Psd,
                || format!("{at}: a limit with a spectrum is of the statistic psd"),
            )?;
        }
        for l in &limits.drive {
            positive(&format!("limits.drive, channel {}", l.channel), l.value)?;
        }
    }
    if let Some(list) = &h.station_limits {
        need(!list.is_empty(), || {
            "station_limits is empty; it is left out when none is known".into()
        })?;
        list.iter().try_for_each(station_limit)?;
    }
    let s = &h.surveys;
    need(s.opening.is_some() == s.repeat_reading.is_some(), || {
        "surveys: opening and repeat_reading go together".into()
    })?;
    need(s.closing.is_some() == s.closing_reading.is_some(), || {
        "surveys: closing and closing_reading go together".into()
    })?;
    for one in s.opening.iter().flatten() {
        survey("surveys.opening", one)?;
    }
    if let Some(one) = &s.closing {
        survey("surveys.closing", one)?;
    }
    if let Some(r) = &s.repeat_reading {
        reading("surveys.repeat_reading", r)?;
    }
    if let Some(r) = &s.closing_reading {
        reading("surveys.closing_reading", r)?;
    }
    gates("surveys.gates", &s.gates)?;
    need(
        s.opening.is_some() == (s.gates.basis == GateBasis::Repeat),
        || "surveys.gates.basis is repeat when there is an opening, and only then".into(),
    )?;
    need(
        h.limits.is_some() || h.levels.iter().all(|l| l.limit_mask.is_none()),
        || "levels.limit_mask: there is a mask and no limits".into(),
    )?;
    per_gauge("validity.highest.gauges", &h.validity.highest.gauges)?;
    need(h.format_minor >= 1 || !h.has_errors(), || {
        "levels.resonances.f_error_hz: minor version 0 has no such member".into()
    })?;
    need(h.format_minor >= 2 || !h.has_bands(), || {
        "surveys: bands_not_judged: minor versions 0 and 1 have no such member".into()
    })?;
    h.climb.as_ref().map_or(Ok(()), |c| {
        need(h.format_minor >= 1, || {
            "climb: minor version 0 has no such member".into()
        })?;
        climb(c)
    })
}

/// The closing state is of a closing survey, and says what its reading does.
fn closing_state(c: &Climb, s: &Surveys) -> Check {
    let Some(state) = c.closing_state else {
        return Ok(());
    };
    let reading = s.closing_reading.as_ref().ok_or_else(|| {
        ModelError::Rule("climb.closing_state: there is no closing survey".into())
    })?;
    let current = s.gates.judge(reading) == Verdict::Current;
    let agrees = match state {
        ClimbClosing::Unchanged => current,
        ClimbClosing::NotBack | ClimbClosing::Different => {
            !current || s.gates.gives(reading, Verdict::Drifted)
        }
        ClimbClosing::NotJudged => true,
    };
    need(agrees, || {
        "climb.closing_state is not what surveys.closing_reading and the gates give".into()
    })
}

/// A climb played no level over the ceiling a person typed for it. The levels are kept to a
/// thousandth, for the rounding of a share to decibels and back.
fn under_typed(c: &Climb) -> Check {
    let Some(t) = &c.typed_ceiling else {
        return Ok(());
    };
    let first = t.typed.first().map_or(0.0, |x| x.share);
    let most = t.typed.iter().map(|x| x.share).fold(0.0, f64::max);
    need(c.ceiling_share <= first * 1.001, || {
        "climb.ceiling_share is over the ceiling that was typed".into()
    })?;
    need(t.highest_share.is_none_or(|x| x <= most * 1.002), || {
        "climb.typed_ceiling.highest_share is over every ceiling that was typed".into()
    })
}

/// What the schema asks of a climb.
fn climb(c: &Climb) -> Check {
    let share = |at: &str, x: f64| {
        need(x > 0.0 && x <= 1.0, || {
            format!("{at} is {x}, not above 0 and at most 1")
        })
    };
    share("climb.ceiling_share", c.ceiling_share)?;
    need(!c.ladder_db.is_empty(), || {
        "climb.ladder_db is empty".into()
    })?;
    need(c.ladder_db.iter().all(|x| *x <= 0.0), || {
        "climb.ladder_db: a level is over the ceiling".into()
    })?;
    if let Some(x) = c.exposure_budget_s {
        positive("climb.exposure_budget_s", x)?;
    }
    if let Some(t) = &c.typed_ceiling {
        let at = "climb.typed_ceiling";
        for (name, s) in [
            ("design", Some(&t.design)),
            ("part_number", t.part_number.as_ref()),
            ("unit", t.unit.as_ref()),
        ] {
            s.map_or(Ok(()), |s| text(&format!("{at}.{name}"), s))?;
        }
        hash(&format!("{at}.setup_sha256"), &t.setup_sha256)?;
        need(!t.typed.is_empty(), || format!("{at}.typed is empty"))?;
        for (i, x) in t.typed.iter().enumerate() {
            let at = format!("{at}.typed[{i}]");
            share(&format!("{at}.share"), x.share)?;
            text(&format!("{at}.by"), &x.by)?;
            text(&format!("{at}.seat"), &x.seat)?;
            text(&format!("{at}.reason"), &x.reason)?;
        }
        if let Some(x) = t.highest_share {
            share(&format!("{at}.highest_share"), x)?;
        }
    }
    let p = &c.protections;
    not_negative("climb.protections.growth_cap_db", p.growth_cap_db)?;
    if let Some(m) = &p.measured_limit {
        let at = "climb.protections.measured_limit";
        share(&format!("{at}.false_cut"), m.false_cut)?;
        not_negative(&format!("{at}.cut_db"), m.cut_db)?;
        not_negative(&format!("{at}.hold_db"), m.hold_db)?;
        for (name, x) in [
            ("early_db", m.early_db),
            ("move_db", m.move_db),
            ("quick_db", m.quick_db),
            ("frame_db", m.frame_db),
        ] {
            x.map_or(Ok(()), |x| not_negative(&format!("{at}.{name}"), x))?;
        }
        need(
            m.move_shift.is_none_or(|x| (0.0..=1.0).contains(&x)),
            || format!("{at}.move_shift is not from 0 to 1"),
        )?;
    }
    if let Some(w) = &p.widened_dips {
        share("climb.protections.widened_dips.shift", w.shift)?;
        not_negative("climb.protections.widened_dips.slack_db", w.slack_db)?;
    }
    if let Some(n) = &p.neighbor_bound {
        positive("climb.protections.neighbor_bound.octaves", n.octaves)?;
        not_negative("climb.protections.neighbor_bound.over_db", n.over_db)?;
    }
    for (i, b) in c.bursts.iter().enumerate() {
        let at = format!("climb.bursts[{i}]");
        need(b.stage_db.is_none_or(|x| x <= 0.0), || {
            format!("{at}.stage_db is over the level asked for")
        })?;
        if let Some(w) = &b.worst {
            counted(&format!("{at}.worst.channel"), w.channel.into())?;
            counted(&format!("{at}.worst.frames"), w.frames)?;
            not_negative(&format!("{at}.worst.f_hz"), w.f_hz)?;
        }
        if let Some(o) = &b.over_limit {
            let at = format!("{at}.over_limit");
            not_negative(&format!("{at}.time_s"), o.time_s)?;
            need(
                !o.exponents.is_empty() && !o.equivalent_s.is_empty(),
                || format!("{at} has no exponents or no times at the limit"),
            )?;
            for x in &o.exponents {
                positive(&format!("{at}.exponents"), *x)?;
            }
            for x in &o.equivalent_s {
                not_negative(&format!("{at}.equivalent_s"), *x)?;
            }
        }
        if let Some(v) = &b.verdict {
            per_gauge(&format!("{at}.verdict.error_db"), &v.error_db)?;
        }
        need(b.reasons.as_ref().is_none_or(|r| !r.is_empty()), || {
            format!("{at}.reasons is empty; it is left out when there are none")
        })?;
        for r in b.reasons.iter().flatten() {
            text(&format!("{at}.reasons"), r)?;
        }
    }
    for (i, e) in c.exposure.iter().enumerate() {
        let at = format!("climb.exposure[{i}]");
        not_negative(&format!("{at}.time_s"), e.time_s)?;
        not_negative(&format!("{at}.ceiling_s"), e.ceiling_s)?;
        need(e.burst.is_some() == (e.part == ClimbPart::Burst), || {
            format!("{at}.burst is there for a burst, and only then")
        })?;
    }
    need(c.notes.as_ref().is_none_or(|n| !n.is_empty()), || {
        "climb.notes is empty; it is left out when there are none".into()
    })?;
    c.notes
        .iter()
        .flatten()
        .try_for_each(|n| text("climb.notes", n))
}

fn station_limit(l: &StationLimit) -> Check {
    let at = format!("station_limits, channel {}", l.channel);
    let figures = [
        l.voltage_peak_v,
        l.voltage_rms_v,
        l.force_random_rms_n,
        l.force_sine_peak_n,
        l.force_shock_peak_n,
        l.velocity_peak_m_per_s,
        l.stroke_peak_to_peak_m,
        l.moving_mass_kg,
    ];
    let mut stated = figures.iter().flatten();
    stated.try_for_each(|&x| positive(&at, x))?;
    opt_text(&at, &l.shaker)?;
    need(figures.iter().any(Option::is_some), || {
        format!("{at}: no figure is stated")
    })
}

pub(crate) fn identity(id: &Identity) -> Check {
    text("identity.design.name", &id.design.name)?;
    opt_text("identity.design.part_number", &id.design.part_number)?;
    opt_text("identity.design.revision", &id.design.revision)?;
    if let Some(unit) = &id.unit {
        text("identity.unit.serial", &unit.serial)?;
    }
    id.setup.channels.iter().try_for_each(channel_row)?;
    let station = &id.setup.station;
    text("station.kind", &station.kind)?;
    for d in &station.devices {
        text("station.devices.id", &d.id)?;
        text("station.devices.model", &d.model)?;
        opt_text("station.devices.serial", &d.serial)?;
    }
    opt_hash(
        "station.calibration_record_sha256",
        &station.calibration_record_sha256,
    )?;
    need(station.experimental != Some(false), || {
        "station.experimental is false; it is left out when the station is not".into()
    })?;
    if let Some(t) = &id.setup.transformations {
        need(t.response.is_some() || t.drive.is_some(), || {
            "transformations is empty; it is left out when there is none".into()
        })?;
        if let Some(r) = &t.response {
            let mut texts = r.rows.iter().chain(&r.units);
            texts.try_for_each(|s| text("transformations.response", s))?;
            distinct("transformations.response.rows", &r.rows)?;
        }
        if let Some(d) = &t.drive {
            let mut texts = d.columns.iter();
            texts.try_for_each(|s| text("transformations.drive.columns", s))?;
            distinct("transformations.drive.columns", &d.columns)?;
        }
    }
    id.setup.declared.as_ref().map_or(Ok(()), declared)
}

fn channel_row(row: &ChannelRow) -> Check {
    let at = format!("channel {}", row.channel);
    counted("channel", row.channel.into())?;
    text(&format!("{at}: label"), &row.label)?;
    text(&format!("{at}: units"), &row.units)?;
    opt_text(&format!("{at}: quantity"), &row.quantity)?;
    degree_of_freedom(&at, row.node, row.direction.as_deref())?;
    if row.role == Role::Drive {
        need(row.units == "V", || {
            format!("{at}: a drive is in V, not {:?}", row.units)
        })?;
        need(row.quantity.is_none(), || {
            format!("{at}: quantity is left out on a drive")
        })?;
    } else {
        need(row.sensitivity.is_some(), || {
            format!("{at}: a gauge states its sensitivity")
        })?;
        need(row.quantity.is_some() || row.node.is_none(), || {
            format!("{at}: a gauge with a node states its quantity")
        })?;
    }
    if let Some(s) = &row.sensor {
        let parts = [&s.make, &s.model, &s.serial];
        need(parts.iter().any(|p| p.is_some()), || {
            format!("{at}: sensor is empty; it is left out when nothing is known")
        })?;
        let mut parts = parts.iter();
        parts.try_for_each(|p| opt_text(&format!("{at}: sensor"), p))?;
    }
    if let Some(s) = &row.sensitivity {
        need(s.mv_per_unit != 0.0, || {
            format!("{at}: the sensitivity is 0")
        })?;
        opt_hash(
            &format!("{at}: sensitivity.record_sha256"),
            &s.record_sha256,
        )?;
    }
    Ok(())
}

fn declared(d: &Declared) -> Check {
    need(
        d.fixture.is_some() || d.mounting.is_some() || d.amplifier_gains.is_some(),
        || "declared is empty; it is left out when nothing was stated".into(),
    )?;
    if let Some(f) = &d.fixture {
        text("declared.fixture.name", &f.name)?;
        opt_text("declared.fixture.part_number", &f.part_number)?;
        opt_text("declared.fixture.serial", &f.serial)?;
    }
    if let Some(m) = &d.mounting {
        let parts = [&m.fasteners, &m.torque, &m.orientation, &m.notes];
        need(parts.iter().any(|p| p.is_some()), || {
            "declared.mounting is empty; it is left out when nothing was stated".into()
        })?;
        let mut parts = parts.iter();
        parts.try_for_each(|p| opt_text("declared.mounting", p))?;
    }
    if let Some(gains) = &d.amplifier_gains {
        need(!gains.is_empty(), || {
            "declared.amplifier_gains is empty; it is left out when none was stated".into()
        })?;
        let mut gains = gains.iter();
        gains.try_for_each(|g| text("declared.amplifier_gains.setting", &g.setting))?;
    }
    Ok(())
}

fn provenance(p: &Provenance) -> Check {
    time("provenance.measured", &p.measured)?;
    text("provenance.software.version", &p.software.version)?;
    opt_text("provenance.software.commit", &p.software.commit)?;
    opt_hash("provenance.parent_model", &p.parent_model)?;
    opt_hash("provenance.seed_model", &p.seed_model)?;
    if let Some(run) = &p.run {
        text("provenance.run.run_uid", &run.run_uid)?;
        text("provenance.run.test", &run.test)?;
        opt_text("provenance.run.folder", &run.folder)?;
    }
    need(
        p.made_by != MadeBy::Refreshed || p.parent_model.is_some(),
        || {
            "provenance.parent_model names the model that was measured when made_by is refreshed"
                .into()
        },
    )?;
    let converted = matches!(p.made_by, MadeBy::Converted | MadeBy::Computed);
    need(converted == p.converted_from.is_some(), || {
        "provenance.converted_from is there when made_by is converted or computed, and only then"
            .into()
    })?;
    need(converted || p.run.is_some(), || {
        "provenance.run is missing; only a converted or computed model may lack it".into()
    })?;
    need(
        p.made_by != MadeBy::Computed || p.source == Source::Sim,
        || {
            "provenance.source is HARDWARE for a computed model; nothing was measured, so it is SIM"
                .into()
        },
    )?;
    if let Some(c) = &p.converted_from {
        text("provenance.converted_from.format", &c.format)?;
        hash("provenance.converted_from.sha256", &c.sha256)?;
        opt_text("provenance.converted_from.setup_hash", &c.setup_hash)?;
    }
    Ok(())
}

fn level(at: &str, l: &Level) -> Check {
    per_gauge(&format!("{at}.reached.gauges"), &l.reached.gauges)?;
    let mut volts = l.drive_rms_v.iter();
    volts.try_for_each(|&x| not_negative(&format!("{at}.drive_rms_v"), x))?;
    not_negative(&format!("{at}.time_at_level_s"), l.time_at_level_s)?;
    let random = l.signal.kind.is_random();
    let statistic = match l.signal.kind {
        SignalKind::RandomSurvey | SignalKind::RandomShaped => ReachedStatistic::BandRms,
        SignalKind::SineDetail => ReachedStatistic::SineAmplitude,
        SignalKind::Pulse => ReachedStatistic::PulsePeak,
    };
    need(l.reached.statistic == statistic, || {
        format!("{at}.reached.statistic is not the one of its signal, {statistic:?}")
    })?;
    need(l.reached.overall_db.is_some() == random, || {
        format!("{at}.reached.overall_db is there for a random level, and only then")
    })?;
    need(random || l.limit_mask.is_none(), || {
        format!("{at}.limit_mask: only a random level has one")
    })?;
    let shaped = l.signal.kind == SignalKind::RandomShaped;
    need(l.signal.spectrum.is_some() == shaped, || {
        format!("{at}.signal.spectrum is there for random_shaped, and only then")
    })?;
    need(l.signal.shaped_to.is_some() == shaped, || {
        format!("{at}.signal.shaped_to is there for random_shaped, and only then")
    })?;
    need(shaped || l.signal.reference_sha256.is_none(), || {
        format!("{at}.signal.reference_sha256 is only for random_shaped")
    })?;
    replay(&format!("{at}.signal"), &l.signal)?;
    need(l.delay.is_some() != random, || {
        format!("{at}.delay is there for a sine or pulse level; a random level's is in random")
    })?;
    if let Some(d) = &l.delay {
        delay(&format!("{at}.delay"), d)?;
    }
    opt_text(&format!("{at}.signal.shaped_to"), &l.signal.shaped_to)?;
    opt_hash(
        &format!("{at}.signal.reference_sha256"),
        &l.signal.reference_sha256,
    )?;
    if let Some(law) = &l.law {
        for (name, s) in [
            ("id", &law.id),
            ("name", &law.name),
            ("version", &law.version),
        ] {
            text(&format!("{at}.law.{name}"), s)?;
        }
        opt_hash(&format!("{at}.law.sha256"), &law.sha256)?;
        for (name, v) in law.params.iter().flatten() {
            need(v.is_number() || v.is_string() || v.is_boolean(), || {
                format!("{at}.law.params.{name} is not a number, a text or a boolean")
            })?;
        }
    }
    need(
        l.signal.kind != SignalKind::Pulse || l.resonances.is_none(),
        || format!("{at}.resonances: a pulse level has no table"),
    )?;
    for r in l.resonances.iter().flatten() {
        let at = format!("{at}.resonances");
        counted(&format!("{at}.mode"), r.mode.into())?;
        positive(&format!("{at}.f_hz"), r.f_hz)?;
        positive(&format!("{at}.damping_ratio"), r.damping_ratio)?;
        if let Some(e) = r.f_error_hz {
            not_negative(&format!("{at}.f_error_hz"), e)?;
        }
        per_gauge(&format!("{at}.peak_response"), &r.peak_response)?;
    }
    if let Some(r) = &l.random {
        random_level(&format!("{at}.random"), r)?;
    }
    for w in l.sine_windows.iter().flatten() {
        let at = format!("{at}.sine_windows");
        if let Some(mode) = w.mode {
            counted(&format!("{at}.mode"), mode.into())?;
        }
        positive(&format!("{at}.f_low_hz"), w.f_low_hz)?;
        positive(&format!("{at}.f_high_hz"), w.f_high_hz)?;
        not_negative(&format!("{at}.sweep_rate_hz_per_s"), w.sweep_rate_hz_per_s)?;
    }
    if let Some(p) = &l.pulse {
        let at = format!("{at}.pulse");
        text(&format!("{at}.shape"), &p.shape)?;
        positive(&format!("{at}.duration_s"), p.duration_s)?;
        positive(&format!("{at}.sample_rate_hz"), p.sample_rate_hz)?;
        positive(&format!("{at}.df_hz"), p.df_hz)?;
        need(p.count >= 1 && p.record_length >= 2, || {
            format!("{at}: count must be at least 1 and record_length at least 2")
        })?;
    }
    Ok(())
}

/// What it takes to play a random signal again.
fn replay(at: &str, s: &Signal) -> Check {
    let none = s.seed.is_none() && s.peak_factor.is_none() && s.ramp_s.is_none();
    need(none || s.kind.is_random(), || {
        format!("{at}: seed, peak_factor and ramp_s are a random signal's")
    })?;
    if let Some(seed) = &s.seed {
        let digits = !seed.is_empty() && seed.bytes().all(|b| b.is_ascii_digit());
        need(digits, || {
            format!("{at}.seed is {seed:?}, not decimal digits")
        })?;
    }
    if let Some(x) = s.peak_factor {
        need(x >= 1.0, || {
            format!("{at}.peak_factor is {x}; it must be 1 or more")
        })?;
    }
    s.ramp_s
        .map_or(Ok(()), |x| not_negative(&format!("{at}.ramp_s"), x))
}

fn delay(at: &str, d: &Delay) -> Check {
    need(d.fitted_s.is_some() == d.strength.is_some(), || {
        format!("{at}: fitted_s and strength go together")
    })?;
    d.strength.map_or(Ok(()), |s| {
        need((0.0..=1.0).contains(&s), || {
            format!("{at}.strength is {s}; it is from 0 to 1")
        })
    })
}

fn random_level(at: &str, r: &Random) -> Check {
    counted(&format!("{at}.frames"), r.frames)?;
    if let Some(n) = r.noise_frames {
        counted(&format!("{at}.noise_frames"), n)?;
    }
    need((0.0..1.0).contains(&r.overlap), || {
        format!("{at}.overlap is {}; it is 0 up to but not 1", r.overlap)
    })?;
    delay(&format!("{at}.delay"), &r.delay)?;
    if let Some(floor) = r.direction_floor {
        need(floor > 0.0 && floor < 1.0, || {
            format!("{at}.direction_floor is {floor}; it is between 0 and 1")
        })?;
    }
    need(
        r.direction_floor.is_some() == r.matrices.directions.is_some(),
        || format!("{at}: direction_floor is there with directions, and only then"),
    )
}

// ---------------------------------------------------------------------------
// What a reader checks at any version
// ---------------------------------------------------------------------------

/// The block file is the one the header names.
pub(crate) fn binary(h: &Header, bytes: &[u8]) -> Check {
    need(h.binary.file == BINARY_FILE, || {
        format!("binary.file is {:?}, not {BINARY_FILE}", h.binary.file)
    })?;
    need(h.binary.bytes == bytes.len() as u64, || {
        format!(
            "{BINARY_FILE} is {} bytes and the header records {}; it is cut short or is not this \
             model's",
            bytes.len(),
            h.binary.bytes
        )
    })?;
    let found = sha256(bytes);
    if h.binary.sha256 != found {
        return Err(ModelError::Hash {
            what: BINARY_FILE,
            stored: h.binary.sha256.clone(),
            found,
        });
    }
    need(bytes.starts_with(MAGIC), || {
        format!("{BINARY_FILE} does not begin with the block file's magic")
    })
}

/// The pointers, lengths, channels, levels and values of a header and its arrays.
pub(crate) fn structure(h: &Header, bytes: &[u8]) -> Check {
    need(h.convention == CONVENTION, || {
        format!("the convention is {:?}, not {CONVENTION:?}", h.convention)
    })?;
    let grid = &h.grid;
    quotient(
        "grid.df_hz",
        grid.df_hz,
        grid.sample_rate_hz,
        grid.frame_length,
    )?;
    need(grid.lines == grid.frame_length / 2 + 1, || {
        format!(
            "grid.lines is {} and a frame of {} has {}",
            grid.lines,
            grid.frame_length,
            grid.frame_length / 2 + 1
        )
    })?;
    let [lo, hi] = h.grid.band;
    need(lo < hi && hi <= h.grid.lines, || {
        format!(
            "grid.band [{lo}, {hi}) is not a range of lines of a grid of {}",
            h.grid.lines
        )
    })?;
    let [from, to] = h.validity.band;
    need(lo <= from && from < to && to <= hi, || {
        format!("validity.band [{from}, {to}) is not inside grid.band [{lo}, {hi})")
    })?;
    channels(h)?;

    let c = Context {
        h,
        bytes,
        b: hi - lo,
        g: h.gauges().len(),
        d: h.drives().len(),
        q: h.controlled_labels().len(),
    };
    c.transformations()?;
    c.count("level_reference.rms", h.level_reference.rms.len(), c.q)?;
    c.count(
        "validity.highest.gauges",
        h.validity.highest.gauges.len(),
        c.g,
    )?;
    for l in h.limits.iter().flat_map(|l| &l.response) {
        if let Some(p) = &l.spectrum {
            let at = format!("limits.response, channel {}: spectrum", l.channel);
            c.array(&at, p, DType::F8, &[c.b], true)?;
        }
    }
    // What each level knows, for the levels after it.
    let mut known = Vec::new();
    for index in 0..h.levels.len() {
        let of = c.level(index, &known)?;
        known.push(of);
    }
    c.random_level("storage.timing_level", h.storage.timing_level)?;
    c.random_level("surveys.reference_level", h.surveys.reference_level)?;
    let surveys = h.surveys.opening.iter().flatten().chain(&h.surveys.closing);
    for level in surveys.filter_map(|s| s.level) {
        c.random_level("the level of a survey", level)?;
    }
    if let Some([first, _]) = &h.surveys.opening {
        need(first.level == Some(h.surveys.reference_level), || {
            "surveys: the first opening survey is kept as a level, the reference level".into()
        })?;
    }
    for (at, r) in [
        ("surveys.repeat_reading", &h.surveys.repeat_reading),
        ("surveys.closing_reading", &h.surveys.closing_reading),
    ] {
        let Some(r) = r else { continue };
        let worst = r.worst_gauge.iter().map(|g| g.channel);
        let bands = r.bands_not_judged.iter().flatten();
        let alone = bands.flat_map(|b| b.gauges.iter().flatten().copied());
        let not_judged = r.gauges_not_judged.iter().flatten().copied();
        for channel in worst.chain(not_judged).chain(alone) {
            need(h.gauges().iter().any(|g| g.channel == channel), || {
                format!("{at} names channel {channel}, which is not a gauge of the model")
            })?;
        }
    }
    for (i, one) in h.climb.iter().flat_map(|c| &c.bursts).enumerate() {
        let at = format!("climb.bursts[{i}]");
        if let Some(level) = one.level {
            c.random_level(&format!("{at}.level"), level)?;
        }
        if let Some(w) = &one.worst {
            let row = h.gauges().iter().any(|r| r.channel == w.channel);
            need(row, || {
                format!("{at}.worst: channel {} is not a gauge", w.channel)
            })?;
        }
        if let Some(o) = &one.over_limit {
            let name = format!("{at}.over_limit.equivalent_s");
            c.count(&name, o.equivalent_s.len(), o.exponents.len())?;
        }
        if let Some(v) = &one.verdict {
            let controls = h.controls().len();
            c.count(
                &format!("{at}.verdict.error_db"),
                v.error_db.len(),
                controls,
            )?;
        }
        if let Some(p) = &one.shaped {
            let name = format!("{at}.shaped");
            c.array(&name, p, DType::U1, &[c.b, 4], false)?;
            let raw = blocks::slice(bytes, p, &name)?;
            need(raw.iter().all(|&x| x <= 1), || {
                format!("{name} holds a value that is neither 0 nor 1")
            })?;
        }
    }
    for e in h.climb.iter().flat_map(|c| &c.exposure) {
        let bursts = h.climb.as_ref().map_or(0, |c| c.bursts.len());
        need(e.burst.is_none_or(|b| b < bursts), || {
            "climb.exposure names a burst that is not there".into()
        })?;
    }
    h.climb
        .as_ref()
        .map_or(Ok(()), |c| closing_state(c, &h.surveys))?;
    h.climb.as_ref().map_or(Ok(()), under_typed)?;
    gates_in_order("surveys.gates", &h.surveys.gates)?;
    let timing = h.levels[h.storage.timing_level].random.as_ref();
    need(timing.is_some_and(|r| r.delay.applied_s == 0.0), || {
        "the timing level's applied_s is not 0".into()
    })?;
    highest(h)?;
    // A later minor version may have arrays this software does not know, so what
    // no known pointer names is not a gap there.
    layout(h, bytes, !is_newer(h.format_minor))
}

/// Channels are distinct, no two rows are the same degree of freedom and quantity,
/// and every channel named elsewhere is a row of the right role.
fn channels(h: &Header) -> Check {
    let rows = &h.identity.setup.channels;
    let numbers: Vec<u32> = rows.iter().map(|r| r.channel).collect();
    distinct("identity.setup.channels", &numbers)?;
    let places: Vec<Place> = rows.iter().filter_map(ChannelRow::place).collect();
    distinct("identity.setup.channels: the places", &places)?;
    need(!h.drives().is_empty() && !h.controls().is_empty(), || {
        "identity.setup.channels needs at least one drive and one control".into()
    })?;
    let named = |at: &str, channel: u32, what: &str, ok: fn(Role) -> bool| {
        let row = rows.iter().find(|r| r.channel == channel);
        need(row.is_some_and(|r| ok(r.role)), || {
            format!("{at} names channel {channel}, which is not {what} of this setup")
        })
    };
    let gauge = |at: &str, c: u32| named(at, c, "a gauge", |r| r != Role::Drive);
    let drive = |at: &str, c: u32| named(at, c, "a drive", |r| r == Role::Drive);

    let s = &h.storage;
    let stored = [s.full_gauges.as_slice(), &s.diagonal_gauges].concat();
    stored.iter().try_for_each(|&c| gauge("storage", c))?;
    distinct("storage: full_gauges and diagonal_gauges", &stored)?;
    let gauges = h.gauges();
    let place = |c: &u32| gauges.iter().position(|r| r.channel == *c);
    for list in [&s.full_gauges, &s.diagonal_gauges] {
        need(list.is_sorted_by_key(place), || {
            "storage: the gauges are not in the order of the rows".into()
        })?;
    }
    for r in h.controls() {
        need(s.full_gauges.contains(&r.channel), || {
            format!(
                "storage.full_gauges leaves out channel {}, a control",
                r.channel
            )
        })?;
    }
    let all = s.full_gauges.len() == h.gauges().len();
    need(all == (s.form == StorageForm::Full), || {
        format!(
            "storage.form is {:?} with {} of {} gauges in full_gauges",
            s.form,
            s.full_gauges.len(),
            h.gauges().len()
        )
    })?;
    if let Some(t) = h.response_transformation() {
        let at = "transformations.response.columns";
        distinct(at, &t.columns)?;
        for &c in &t.columns {
            named(at, c, "a control", |r| r == Role::Control)?;
        }
    }
    if let Some(t) = h.drive_transformation() {
        let at = "transformations.drive.rows";
        distinct(at, &t.rows)?;
        t.rows.iter().try_for_each(|&c| drive(at, c))?;
        need(t.rows.len() == h.drives().len(), || {
            format!("{at} leaves out a drive")
        })?;
    }
    let declared = h.identity.setup.declared.as_ref();
    let gains = declared.and_then(|d| d.amplifier_gains.as_ref());
    for g in gains.into_iter().flatten() {
        named("declared.amplifier_gains", g.channel, "a row", |_| true)?;
    }
    if let Some(l) = &h.limits {
        for l in &l.response {
            gauge("limits.response", l.channel)?;
        }
        for l in &l.drive {
            drive("limits.drive", l.channel)?;
        }
    }
    let limited = h.station_limits.iter().flatten().map(|l| l.channel);
    let limited: Vec<u32> = limited.collect();
    limited
        .iter()
        .try_for_each(|&c| drive("station_limits", c))?;
    distinct("station_limits", &limited)?;
    for w in h
        .levels
        .iter()
        .filter_map(|l| l.sine_windows.as_ref())
        .flatten()
    {
        drive("sine_windows.drive", w.drive)?;
    }
    Ok(())
}

/// A header, its arrays, and the sizes the guide names.
struct Context<'a> {
    h: &'a Header,
    bytes: &'a [u8],
    b: usize,
    g: usize,
    d: usize,
    q: usize,
}

impl Context<'_> {
    fn count(&self, at: &str, len: usize, want: usize) -> Check {
        need(len == want, || format!("{at} has {len} values, not {want}"))
    }

    fn random_level(&self, at: &str, level: usize) -> Check {
        let l = self.h.levels.get(level);
        need(l.is_some_and(|l| l.signal.kind.is_random()), || {
            format!("{at} names level {level}, which is not a random level of this model")
        })
    }

    /// The pointer has the type and shape the guide gives it, fits the file, and
    /// its values are finite (or `NaN`, where that is allowed).
    fn array(&self, at: &str, p: &ArrayRef, dtype: DType, shape: &[usize], nan: bool) -> Check {
        need(p.dtype == dtype && p.shape == shape, || {
            format!(
                "{at} is {:?} of shape {:?}, not {dtype:?} of shape {shape:?}",
                p.dtype, p.shape
            )
        })?;
        let raw = blocks::slice(self.bytes, p, at)?;
        if !matches!(dtype, DType::F8 | DType::C16) {
            return Ok(());
        }
        let bad = raw.as_chunks().0.iter().position(|b| {
            let x = f64::from_le_bytes(*b);
            !(x.is_finite() || nan && x.is_nan())
        });
        need(bad.is_none(), || {
            let k = bad.unwrap_or(0) / (dtype.size() as usize / 8);
            format!("{at} holds a value that is not finite, at element {k}")
        })
    }

    /// The diagonal of a packed matrix is real and not negative.
    fn diagonal(&self, at: &str, p: &ArrayRef, n: usize) -> Check {
        let packed = blocks::c64s(self.bytes, p, at)?;
        for (line, row) in packed
            .chunks_exact(HermitianStack::packed_len(n))
            .enumerate()
        {
            for i in 0..n {
                let x = row[HermitianStack::packed_index(n, i, i)];
                need(x.im == 0.0 && x.re >= 0.0, || {
                    format!("{at}: line {line}, element ({i}, {i}) is {x}, not a real power")
                })?;
            }
        }
        Ok(())
    }

    fn transformations(&self) -> Check {
        let lines = |p: &ArrayRef| {
            if p.shape.first() == Some(&1) {
                1
            } else {
                self.b
            }
        };
        if let Some(t) = self.h.response_transformation() {
            let at = "transformations.response";
            self.count(&format!("{at}.units"), t.units.len(), t.rows.len())?;
            let shape = [lines(&t.values), t.rows.len(), t.columns.len()];
            self.array(
                &format!("{at}.values"),
                &t.values,
                DType::C16,
                &shape,
                false,
            )?;
        }
        if let Some(t) = self.h.drive_transformation() {
            let shape = [lines(&t.values), t.rows.len(), t.columns.len()];
            let at = "transformations.drive.values";
            self.array(at, &t.values, DType::C16, &shape, false)?;
        }
        Ok(())
    }

    /// Check a level, given what the earlier ones know, and say what it knows itself.
    fn level(&self, index: usize, known: &[Option<Known>]) -> Result<Option<Known>, ModelError> {
        let (b, g, d) = (self.b, self.g, self.d);
        let l = &self.h.levels[index];
        let at = format!("levels[{index}]");
        self.count(&format!("{at}.reached.gauges"), l.reached.gauges.len(), g)?;
        self.count(&format!("{at}.drive_rms_v"), l.drive_rms_v.len(), d)?;
        let modes = l.resonances.iter().flatten().map(|r| r.mode);
        distinct(&format!("{at}.resonances.mode"), &modes.collect::<Vec<_>>())?;
        for r in l.resonances.iter().flatten() {
            let name = format!("{at}.resonances.peak_response");
            self.count(&name, r.peak_response.len(), g)?;
        }
        if let Some(p) = &l.signal.spectrum {
            let name = format!("{at}.signal.spectrum");
            self.array(&name, p, DType::F8, &[b, self.q], false)?;
        }
        if let Some(p) = &l.limit_mask {
            let name = format!("{at}.limit_mask");
            let limits = self.h.limits.as_ref();
            let n = limits.map_or(0, |l| l.response.len() + l.drive.len());
            self.array(&name, p, DType::U1, &[b, n], false)?;
            let raw = blocks::slice(self.bytes, p, &name)?;
            need(raw.iter().all(|&x| x <= 1), || {
                format!("{name} holds a value that is neither 0 nor 1")
            })?;
        }
        let kind = l.signal.kind;
        need(
            l.random.is_some() == kind.is_random()
                && l.sine_windows.is_some() == (kind == SignalKind::SineDetail)
                && l.pulse.is_some() == (kind == SignalKind::Pulse),
            || format!("{at} is of kind {kind:?} and does not hold that measurement alone"),
        )?;
        let mut knows = None;
        if let Some(r) = &l.random {
            let at = format!("{at}.random.matrices");
            self.matrices(&at, &r.matrices)?;
            knows = Some(self.directions(index, &at, &r.matrices, known)?);
        }
        for w in l.sine_windows.iter().flatten() {
            let at = format!("{at}.sine_windows");
            let p = w.frequency.shape.first().copied().unwrap_or(0);
            for (name, array, dtype, shape) in [
                ("frequency", &w.frequency, DType::F8, &[p][..]),
                ("response", &w.response, DType::C16, &[p, g]),
                ("drive_voltage", &w.drive_voltage, DType::C16, &[p]),
            ] {
                self.array(&format!("{at}.{name}"), array, dtype, shape, false)?;
            }
        }
        if let Some(p) = &l.pulse {
            let at = format!("{at}.pulse");
            let lines = p.response_spectra.shape.get(1).copied().unwrap_or(0);
            need(lines <= p.record_length / 2 + 1, || {
                format!(
                    "{at}: {lines} lines are more than a record of {} has",
                    p.record_length
                )
            })?;
            let n = p.count;
            for (name, p, dtype, shape) in [
                ("peaks", &p.peaks, DType::F8, &[n, g][..]),
                (
                    "response_spectra",
                    &p.response_spectra,
                    DType::C16,
                    &[n, lines, g],
                ),
                (
                    "drive_spectra",
                    &p.drive_spectra,
                    DType::C16,
                    &[n, lines, d],
                ),
            ] {
                self.array(&format!("{at}.{name}"), p, dtype, shape, false)?;
            }
        }
        Ok(knows)
    }

    fn matrices(&self, at: &str, m: &Matrices) -> Check {
        let (b, g, d) = (self.b, self.g, self.d);
        let full = HermitianStack::packed_len(self.h.storage.full_gauges.len());
        let n = self.h.storage.diagonal_gauges.len();
        need(m.response_diagonal.is_some() == (n > 0), || {
            format!("{at}.response_diagonal is there when there are diagonal gauges, and only then")
        })?;
        need(
            m.noise_diagonal.is_some() == (n > 0 && m.noise.is_some()),
            || format!("{at}.noise_diagonal is there with noise when there are diagonal gauges"),
        )?;
        let packed_drive = HermitianStack::packed_len(d);
        for (name, p, dtype, shape) in [
            ("response", Some(&m.response), DType::C16, &[b, full][..]),
            (
                "response_diagonal",
                m.response_diagonal.as_ref(),
                DType::F8,
                &[b, n],
            ),
            ("drive", Some(&m.drive), DType::C16, &[b, packed_drive]),
            ("cross", Some(&m.cross), DType::C16, &[b, g, d]),
            ("noise", m.noise.as_ref(), DType::C16, &[b, full]),
            (
                "noise_diagonal",
                m.noise_diagonal.as_ref(),
                DType::F8,
                &[b, n],
            ),
            ("directions", m.directions.as_ref(), DType::C16, &[b, d, d]),
            (
                "direction_source",
                m.direction_source.as_ref(),
                DType::I4,
                &[b, d],
            ),
        ] {
            if let Some(p) = p {
                self.array(&format!("{at}.{name}"), p, dtype, shape, false)?;
            }
        }
        let f = self.h.storage.full_gauges.len();
        self.diagonal(&format!("{at}.response"), &m.response, f)?;
        self.diagonal(&format!("{at}.drive"), &m.drive, d)?;
        if let Some(p) = &m.noise {
            self.diagonal(&format!("{at}.noise"), p, f)?;
        }
        for (name, p) in [
            ("response_diagonal", &m.response_diagonal),
            ("noise_diagonal", &m.noise_diagonal),
        ] {
            if let Some(p) = p {
                let at = format!("{at}.{name}");
                let values = blocks::f64s(self.bytes, p, &at)?;
                let mut values = values.into_iter();
                values.try_for_each(|x| not_negative(&at, x))?;
            }
        }
        Ok(())
    }

    /// The directions are orthonormal, each one's source is a level the guide allows
    /// and that knows the whole of it, and a measured direction was driven.
    fn directions(
        &self,
        index: usize,
        at: &str,
        m: &Matrices,
        known: &[Option<Known>],
    ) -> Result<Known, ModelError> {
        need(
            m.directions.is_some() == m.direction_source.is_some(),
            || format!("{at}: directions and direction_source go together"),
        )?;
        let (Some(v), Some(s)) = (&m.directions, &m.direction_source) else {
            let drive = blocks::hermitian(self.bytes, &m.drive, self.d, at)?;
            return Known::driven(&drive, index);
        };
        let d = self.d;
        let v = blocks::c64s(self.bytes, v, at)?;
        let source = blocks::i32s(self.bytes, s, at)?;
        let drive = blocks::hermitian(self.bytes, &m.drive, d, at)?;
        for (line, v) in v.chunks_exact(d * d).enumerate() {
            for (i, j) in (0..d * d).map(|k| (k / d, k % d)).filter(|(i, j)| i <= j) {
                let unit = if i == j { 1.0 } else { 0.0 };
                let inner: C64 = (0..d).map(|r| v[r * d + i].conj() * v[r * d + j]).sum();
                need((inner - unit).norm() <= DIRECTION_TOLERANCE, || {
                    format!("{at}: line {line}, directions {i} and {j} are not orthonormal")
                })?;
            }
        }
        for (k, &s) in source.iter().enumerate() {
            let (line, j) = (k / d, k % d);
            let own = usize::try_from(s) == Ok(index);
            let earlier = usize::try_from(s).ok().and_then(|s| known.get(s)?.as_ref());
            need(s == -1 || own || earlier.is_some(), || {
                format!(
                    "{at}.direction_source: line {line}, direction {j} comes from {s}, which is \
                     neither this level, an earlier random level nor -1"
                )
            })?;
            if own {
                let p = quadratic(&drive, line, &v[line * d * d..], j, j).re;
                need(p > 0.0, || {
                    format!(
                        "{at}: line {line}, direction {j} is given as measured and has no drive \
                         power ({p})"
                    )
                })?;
            } else if let Some(earlier) = earlier {
                let v: Vec<C64> = (0..d).map(|r| v[line * d * d + r * d + j]).collect();
                need(earlier.whole(line, &v), || {
                    format!(
                        "{at}: line {line}, direction {j} is carried from level {s}, which does \
                         not know the whole of it"
                    )
                })?;
            }
        }
        Known::new(d, &v, &source)
    }
}

/// The rate over the length, to 1 part in 10^9.
fn quotient(at: &str, df: f64, rate: f64, n: usize) -> Check {
    let want = rate / n as f64;
    need((df - want).abs() <= 1e-9 * want, || {
        format!("{at} is {df} Hz and the rate over the length is {want} Hz")
    })
}

/// `v_i^H G v_j` on one line, `v` that line's directions, one to a column.
pub(crate) fn quadratic(g: &HermitianStack, line: usize, v: &[C64], i: usize, j: usize) -> C64 {
    let d = g.n();
    let mut sum = C64::new(0.0, 0.0);
    for r in 0..d {
        for c in 0..d {
            sum += v[r * d + i].conj() * g.get(line, r, c) * v[c * d + j];
        }
    }
    sum
}

/// Every pointer in a JSON value: the objects with a pointer's four members.
fn pointers(value: &serde_json::Value, out: &mut Vec<ArrayRef>) {
    match value {
        serde_json::Value::Object(o) => {
            if o.len() == 4 && o.contains_key("dtype") {
                out.extend(serde_json::from_value::<ArrayRef>(value.clone()));
            } else {
                o.values().for_each(|v| pointers(v, out));
            }
        }
        serde_json::Value::Array(a) => a.iter().for_each(|v| pointers(v, out)),
        _ => {}
    }
}

/// No two arrays overlap and, when `filled` is asked for, the arrays, padded with
/// zeros to 8 bytes, fill the file.
fn layout(h: &Header, bytes: &[u8], filled: bool) -> Check {
    let value = serde_json::to_value(h).map_err(|e| ModelError::Rule(e.to_string()))?;
    let mut all = Vec::new();
    pointers(&value, &mut all);
    // The same pointer twice is one array serving two places.
    let mut seen = HashSet::new();
    all.retain(|p| seen.insert(p.clone()));
    all.sort_by_key(|p| p.offset);
    let mut end = MAGIC.len() as u64;
    for p in &all {
        need(p.offset >= end, || {
            format!("the array at {} overlaps the one before it", p.offset)
        })?;
        need(!filled || p.offset == end, || {
            format!("the bytes from {end} to {} belong to no array", p.offset)
        })?;
        let stop = p.offset + p.length;
        if !filled {
            end = stop;
            continue;
        }
        end = stop.next_multiple_of(8);
        let padding = bytes.get(stop as usize..end as usize);
        need(padding.is_some_and(|b| b.iter().all(|&x| x == 0)), || {
            format!(
                "the array at {} is not padded with zeros to 8 bytes",
                p.offset
            )
        })?;
    }
    need(!filled || end == bytes.len() as u64, || {
        format!(
            "the arrays end at {end} and {BINARY_FILE} at {}",
            bytes.len()
        )
    })
}

// ---------------------------------------------------------------------------
// What a writer is held to
// ---------------------------------------------------------------------------

/// The statements of the guide a reader is not asked to check: a model that breaks
/// one reads without an error and misleads.
pub(crate) fn writer(m: &ArticleModel) -> Check {
    let h = m.header();
    delays(h)?;
    let mut known = Vec::new();
    for (index, l) in h.levels.iter().enumerate() {
        let mut knows = None;
        if let Some(r) = &l.random {
            figures(m, index, l)?;
            directions(m, index, r, &known)?;
            let of = m.directions(index)?;
            knows = Some(Known::new(h.drives().len(), of.vectors.data(), &of.source)?);
        }
        known.push(knows);
        for w in l.sine_windows.iter().flatten() {
            let f = m.f64s(&w.frequency)?;
            need(
                w.f_low_hz <= w.f_high_hz && f.windows(2).all(|f| f[0] < f[1]),
                || format!("levels[{index}].sine_windows: the frequencies do not rise"),
            )?;
        }
        if let Some(p) = &l.pulse {
            let at = format!("levels[{index}].pulse.df_hz");
            quotient(&at, p.df_hz, p.sample_rate_hz, p.record_length)?;
        }
    }
    Ok(())
}

/// A random level's `reached` and `drive_rms_v` are its own matrices' figures: they
/// are what a reader finds the level by, and it does not work them out again.
fn figures(m: &ArticleModel, index: usize, l: &Level) -> Check {
    let h = m.header();
    let rms = |power: &[f64]| (h.grid.df_hz * power.iter().sum::<f64>()).sqrt();
    let same = |at: String, stated: Option<f64>, found: f64| {
        let ok = stated.is_some_and(|x| (x - found).abs() <= RMS_TOLERANCE * found);
        need(ok, || {
            format!("levels[{index}].{at} is {stated:?} and the matrices give {found}")
        })
    };
    let power = m.autospectra(index)?;
    for (i, power) in power.iter().enumerate() {
        // With no autospectrum stored there is nothing to compare with.
        if let Some(power) = power {
            let at = format!("reached.gauges[{i}]");
            same(at, l.reached.gauges[i], rms(power))?;
        }
    }
    let drive = m.drive_matrix(index)?;
    for (j, &stated) in l.drive_rms_v.iter().enumerate() {
        let power: Vec<f64> = (0..drive.lines()).map(|b| drive.get(b, j, j).re).collect();
        same(format!("drive_rms_v[{j}]"), Some(stated), rms(&power))?;
    }
    let controlled = m.controlled_autospectra(index)?;
    let ratios = controlled.iter().zip(&h.level_reference.rms);
    let mean = ratios.map(|(p, r)| (rms(p) / r).powi(2)).sum::<f64>() / controlled.len() as f64;
    let (stated, found) = (l.reached.overall_db, 10.0 * mean.log10());
    let ok = stated.is_some_and(|x| (x - found).abs() <= DB_TOLERANCE);
    need(ok, || {
        format!("levels[{index}].reached.overall_db is {stated:?} and the matrices give {found}")
    })
}

/// Each level's `applied_s` is the one the guide's rule gives.
fn delays(h: &Header) -> Check {
    let timing = h.storage.timing_level;
    // The strongest fit so far, the earlier one on a tie.
    let mut best: Option<(f64, f64)> = None;
    let mut last = None;
    for (index, l) in h.levels.iter().enumerate() {
        let Some(own) = l.random.as_ref().map(|r| &r.delay).or(l.delay.as_ref()) else {
            continue;
        };
        need(index != timing || own.fitted_s.is_none(), || {
            "the timing level has a fitted_s; the others are fitted to it".into()
        })?;
        let fit = own.strength.zip(own.fitted_s);
        let want = if index == timing {
            Some(0.0)
        } else if l.random.is_some() {
            if fit.is_some_and(|(s, _)| best.is_none_or(|(held, _)| s > held)) {
                best = fit;
            }
            Some(best.map_or(0.0, |(_, d)| d))
        } else {
            // With no random level before it there is nothing to take.
            own.fitted_s.or(last)
        };
        need(want.is_none_or(|want| want == own.applied_s), || {
            format!(
                "levels[{index}]: applied_s is {} and the fits so far give {want:?}",
                own.applied_s
            )
        })?;
        if l.random.is_some() {
            last = Some(own.applied_s);
        }
    }
    Ok(())
}

/// `validity.highest` is the largest figure of the random levels: it is what keeps
/// a reader from going past what was measured.
fn highest(h: &Header) -> Check {
    let random = h.levels.iter().filter(|l| l.signal.kind.is_random());
    let reached: Vec<&Reached> = random.map(|l| &l.reached).collect();
    let largest = |values: &mut dyn Iterator<Item = Option<f64>>| values.flatten().reduce(f64::max);
    let overall = largest(&mut reached.iter().map(|r| r.overall_db));
    let stated = &h.validity.highest;
    need(overall == Some(stated.overall_db), || {
        format!(
            "validity.highest.overall_db is {} and the levels reached {overall:?}",
            stated.overall_db
        )
    })?;
    for (i, &x) in stated.gauges.iter().enumerate() {
        let most = largest(&mut reached.iter().map(|r| r.gauges[i]));
        need(most == x, || {
            format!("validity.highest.gauges[{i}] is {x:?} and the levels reached {most:?}")
        })?;
    }
    Ok(())
}

/// The stored directions are the drive matrix's eigenvectors, strongest first, the
/// record of what was measured is the floor's, and each of the rest is carried from
/// the last earlier level that knows the whole of it.
fn directions(m: &ArticleModel, index: usize, r: &Random, known: &[Option<Known>]) -> Check {
    let drive = m.drive_matrix(index)?;
    let (Some(v), Some(s), Some(floor)) = (
        &r.matrices.directions,
        &r.matrices.direction_source,
        r.direction_floor,
    ) else {
        let found = m.directions(index)?;
        let short = found.source.iter().position(|&s| s < 0);
        return need(short.is_none(), || {
            format!(
                "levels[{index}], line {}: a direction was not driven, and the level has no \
                 directions that say so",
                short.unwrap_or(0) / drive.n()
            )
        });
    };
    let (v, source) = (m.c64s(v)?, m.i32s(s)?);
    let d = drive.n();
    for line in 0..drive.lines() {
        let at = |what: String| format!("levels[{index}], line {line}: {what}");
        let v = &v[line * d * d..(line + 1) * d * d];
        let p: Vec<f64> = (0..d)
            .map(|j| quadratic(&drive, line, v, j, j).re)
            .collect();
        let most = p.iter().copied().fold(0.0, f64::max);
        for i in 0..d {
            for j in i + 1..d {
                let mixed = quadratic(&drive, line, v, i, j).norm();
                need(mixed <= DIRECTION_TOLERANCE * most, || {
                    at(format!(
                        "directions {i} and {j} are not eigenvectors of the drive matrix"
                    ))
                })?;
            }
            need(
                i == 0 || p[i] <= p[i - 1] + DIRECTION_TOLERANCE * most,
                || at("the directions are not in order of power, largest first".into()),
            )?;
            // Within rounding of the floor either answer is the writer's to give.
            let from = source[line * d + i];
            let measured = from == index as i32;
            let slack = 1e-9 * most;
            let wrong = if measured {
                p[i] < floor * most - slack
            } else {
                p[i] > floor * most + slack
            };
            need(!wrong, || {
                at(format!(
                    "direction {i} has {:.3e} of the strongest one's power against a floor of \
                     {floor}, and its source is {from}",
                    p[i] / most
                ))
            })?;
            if !measured {
                let one: Vec<C64> = (0..d).map(|r| v[r * d + i]).collect();
                let whole = |k: &Option<Known>| k.as_ref().is_some_and(|k| k.whole(line, &one));
                let last = known.iter().rposition(whole).map_or(-1, |s| s as i32);
                need(from == last, || {
                    at(format!(
                        "the source of direction {i} is {from}, and the last level that knows the \
                         whole of it is {last}"
                    ))
                })?;
            }
        }
    }
    Ok(())
}
