//! A stored model, a check against it, and the ledger: the golden model's highest level is
//! changed in memory the way an article or a station changes, and checked against itself.

mod common;

use common::{golden, golden_dir, Scratch};
use hertzforge_article_model::check::{
    check, scaled, unit_scales, Check, CheckInput, Directions, GaugeCondition, Pattern, Resonance,
    SetupState, Uncertainty, Verdict,
};
use hertzforge_article_model::ledger::{Action, ActionKind, CheckKind, Checked, Entry};
use hertzforge_article_model::{ArticleModel, Ledger, C64};
use serde_json::Value;
use std::f64::consts::PI;

/// Everything a check of one level takes from the model.
struct Stored {
    model: ArticleModel,
    level: usize,
    freqs: Vec<f64>,
    h: Vec<C64>,
    vectors: Vec<C64>,
    measured: Vec<bool>,
    coherence: Vec<f64>,
    resonances: Vec<Resonance>,
}

impl Stored {
    fn new(level: usize) -> Self {
        let model = golden();
        let r = model.response(level).unwrap();
        let lines = r.complete.len();
        assert!(r.complete.iter().all(|&c| c));
        let coherence = model.multiple_coherence(level).unwrap();
        let table = model.header().levels[level].resonances.as_ref().unwrap();
        Stored {
            level,
            freqs: model.header().grid.frequencies(),
            h: r.frf.data().to_vec(),
            vectors: r.directions.data().to_vec(),
            measured: (0..lines).flat_map(|line| r.measured(line)).collect(),
            coherence: (0..lines)
                .flat_map(|b| coherence.iter().map(move |c| c.as_ref().unwrap()[b]))
                .collect(),
            resonances: table.iter().map(Resonance::from).collect(),
            model,
        }
    }

    /// The stored response with `factor(frequency, gauge)` on each element.
    fn changed(&self, factor: impl Fn(f64, usize) -> C64) -> Vec<C64> {
        let (g, d) = (3, 2);
        let of = |(k, h): (usize, &C64)| h * factor(self.freqs[k / (g * d)], k / d % g);
        self.h.iter().enumerate().map(of).collect()
    }

    fn check(&self, now: &[C64], setup: SetupState, conditions: &[GaugeCondition]) -> Check {
        let header = self.model.header();
        let gauges = header.gauges();
        let d = header.drives().len();
        let scales = unit_scales(&gauges, d, &self.h).unwrap();
        let random = header.levels[self.level].random.as_ref().unwrap();
        let input = CheckInput {
            gauges: gauges.len(),
            drives: d,
            freqs_hz: &self.freqs,
            stored: &scaled(&self.h, d, &scales),
            measured: &scaled(now, d, &scales),
            burst: Uncertainty {
                coherence: &self.coherence,
                averages: 0.95 * random.frames as f64,
            },
            stored_uncertainty: None,
            directions: Some(Directions {
                measured: &self.measured,
                vectors: Some(&self.vectors),
            }),
            conditions: Some(conditions),
            resonances: &self.resonances,
            gates: header.surveys.gates,
            setup,
            sample_s: 1.0 / header.grid.sample_rate_hz,
        };
        let c = check(&input).unwrap();
        println!("{c:#?}");
        c
    }

    fn entry(&self, c: &Check, setup: SetupState, serial: &str) -> Entry {
        let h = self.model.header();
        let j = c.judgment(&h.gauges(), &h.drives()).unwrap();
        assert_eq!(j.alarms(), c.alarms);
        Entry {
            seq: 0,
            time: h.provenance.measured.clone(),
            kind: CheckKind::BeforeTest,
            source: h.provenance.source,
            run: h.provenance.run.clone().unwrap(),
            checked: Checked {
                unit_serial: Some(serial.into()),
                setup_sha256: self.model.setup_sha256().unwrap(),
            },
            declared_by: None,
            setup,
            drive_rms_v: None,
            drive_peak_v: None,
            gauge_peaks: None,
            overall_db: None,
            time_at_level_s: None,
            reading: j.reading,
            gates: j.gates,
            verdict: j.verdict,
            sorting: j.sorting,
            extent: j.extent,
            worst_band_noise: j.worst_band_noise,
            action: Action {
                kind: ActionKind::Recorded,
                child_model: None,
                person: None,
                note: None,
            },
        }
    }
}

const FINE: [GaugeCondition; 3] = [GaugeCondition::Ok; 3];

fn late(f: f64, by: f64) -> C64 {
    C64::from_polar(1.0, -2.0 * PI * f * by)
}

/// What takes the structure's resonance at 94 Hz to 2 percent above it.
fn moved(f: f64) -> C64 {
    let pole = |f0: f64| C64::new(f0 * f0 - f * f, 2.0 * 0.08 * f0 * f);
    pole(94.0) / pole(1.02 * 94.0)
}

#[test]
fn a_model_is_checked_and_its_ledger_kept() {
    let stored = Stored::new(golden().highest_level().unwrap());
    assert_eq!(stored.level, 1);
    // The level drove one direction in earnest, and only that one is compared.
    assert!(stored
        .measured
        .as_chunks()
        .0
        .iter()
        .all(|m| *m == [true, false]));

    let delayed = stored.check(
        &stored.changed(|f, _| late(f, 1e-3)),
        SetupState::Same,
        &FINE,
    );
    assert_eq!(delayed.verdict, Verdict::Current);
    assert!((delayed.delay.unwrap().fitted_s - 1e-3).abs() < 1e-8);
    assert_eq!(delayed.sorting.len(), 1);
    assert_eq!(delayed.sorting[0].pattern, Pattern::DelayChanged);

    let shifted = stored.check(&stored.changed(|f, _| moved(f)), SetupState::Same, &FINE);
    assert_eq!(shifted.verdict, Verdict::Drifted);

    let one_gauge = |_: f64, g: usize| C64::new(if g == 2 { 1.5 } else { 1.0 }, 0.0);
    let scaled = stored.check(&stored.changed(one_gauge), SetupState::Same, &FINE);
    assert_eq!(scaled.verdict, Verdict::Changed);
    assert_eq!(scaled.sorting[0].pattern, Pattern::OneGauge);
    let elsewhere = stored.check(&stored.changed(one_gauge), SetupState::OtherUnit, &FINE);
    assert_eq!(elsewhere.verdict, Verdict::ComparedOnly);

    let scratch = Scratch::new("checked");
    let path = scratch.at("ledger.json");
    let model = stored.model.content_hash();
    Ledger::new(model).unwrap().create(&path).unwrap();
    for (c, setup, serial) in [
        (&delayed, SetupState::Same, "001"),
        (&scaled, SetupState::Same, "001"),
        (&shifted, SetupState::Same, "001"),
        (&elsewhere, SetupState::OtherUnit, "002"),
    ] {
        Ledger::append(&path, model, &stored.entry(c, setup, serial)).unwrap();
    }
    let ledger = Ledger::read(&path).unwrap();
    assert_eq!(ledger.last().unwrap().verdict, Verdict::ComparedOnly);
    let own = ledger.last_own().unwrap();
    assert_eq!((own.seq, own.verdict), (3, Verdict::Drifted));
    // The entry has the check's reading, and names the worst gauge by its channel.
    let mut read = own.reading.clone().unwrap();
    let worst = read.worst_gauge.take().unwrap();
    assert_eq!(Some(read), shifted.reading);
    let values = shifted.gauges.iter().filter_map(|g| g.worst.as_ref());
    let largest = values.map(|w| w.value).fold(0.0, f64::max);
    assert!((1..=3).contains(&worst.channel) && worst.value == largest);
    let gauge = &ledger.entries[1].sorting[0].gauges.as_ref().unwrap()[0];
    let named = (gauge.channel, gauge.node, gauge.direction.as_deref());
    assert_eq!(named, (3, Some(103), Some("Y+")));
}

/// A level that drove every direction also says which resonance moved.
#[test]
fn a_full_survey_names_the_resonance_that_moved() {
    let stored = Stored::new(0);
    let shift = |f: f64, _: usize| {
        let pole = |f0: f64| C64::new(f0 * f0 - f * f, 2.0 * 0.08 * f0 * f);
        pole(96.0) / pole(1.02 * 96.0)
    };
    let c = stored.check(&stored.changed(shift), SetupState::Same, &FINE);
    assert!(matches!(c.verdict, Verdict::Drifted | Verdict::Changed));
    assert_eq!(c.sorting[0].pattern, Pattern::ResonanceMoved);
    assert_eq!(c.sorting[0].modes, [1]);
    let s = &c.reading.as_ref().unwrap().resonance_shifts[0];
    assert!((s.shift_percent - 2.0).abs() < 0.2, "{s:?}");
}

/// The entry of a real check has the schema's members, kinds and names and no others.
#[test]
fn a_checks_entry_fits_the_ledgers_schema() {
    let stored = Stored::new(0);
    let read = |name: &str| -> Value {
        let path = golden_dir().join("..").join(name);
        serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap()
    };
    let schemas = [
        read("model-ledger.schema.json"),
        read("article-model.schema.json"),
    ];
    let pole = |f: f64, f0: f64, z: f64| C64::new(f0 * f0 - f * f, 2.0 * z * f0 * f);
    let one_gauge = |_: f64, g: usize| C64::new(if g == 1 { 1.3 } else { 1.0 }, 0.0);
    let saturated = [
        GaugeCondition::Ok,
        GaugeCondition::Ok,
        GaugeCondition::Saturated,
    ];
    let same = SetupState::Same;
    let checks = [
        stored.check(
            &stored.changed(|f, _| pole(f, 96.0, 0.08) / pole(f, 97.9, 0.08) * late(f, 3e-3)),
            same,
            &FINE,
        ),
        stored.check(&stored.changed(|_, _| C64::new(-1.3, 0.0)), same, &FINE),
        stored.check(&stored.changed(one_gauge), same, &FINE),
        stored.check(&stored.h, same, &saturated),
    ];
    let mut patterns = Vec::new();
    for c in &checks {
        let entry = serde_json::to_value(stored.entry(c, same, "001")).unwrap();
        fits(&schemas, 0, "/$defs/entry", &entry, "entry");
        assert!(entry["reading"]["resonance_shifts"][0]["moved"].is_boolean());
        assert!(entry["extent"]["kind"].is_string() && entry["worst_band_noise"].is_number());
        patterns.extend(c.sorting.iter().map(|f| f.pattern));
    }
    for p in [
        Pattern::ResonanceMoved,
        Pattern::DelayChanged,
        Pattern::OneGauge,
        Pattern::CommonGain,
        Pattern::GaugeSaturated,
    ] {
        assert!(patterns.contains(&p), "{p:?} in {patterns:?}");
    }
    let entry = stored.entry(&checks[1], same, "001");
    let note = entry.sorting[0].note.as_deref();
    assert_eq!(note, Some("The sign is reversed"));
}

/// Holds `value` to the parts of JSON Schema that name members and values: `$ref`, `type`,
/// `enum`, `required` and `additionalProperties`. `at` is a place in schema `of`.
fn fits(schemas: &[Value; 2], of: usize, at: &str, value: &Value, name: &str) {
    let rule = schemas[of].pointer(at).unwrap();
    if let Some(to) = rule.get("$ref").and_then(Value::as_str) {
        let (file, place) = to.split_once('#').unwrap();
        let of = if file.is_empty() { of } else { 1 };
        return fits(schemas, of, place, value, name);
    }
    if let Some(kind) = rule.get("type").and_then(Value::as_str) {
        let ok = match kind {
            "object" => value.is_object(),
            "array" => value.is_array(),
            "string" => value.is_string(),
            "boolean" => value.is_boolean(),
            "integer" => value.is_u64() || value.is_i64(),
            _ => value.is_number(),
        };
        assert!(ok, "{name} is not {kind}: {value}");
    }
    if let Some(names) = rule.get("enum").and_then(Value::as_array) {
        assert!(names.contains(value), "{name}: {value}");
    }
    for member in rule
        .get("required")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let member = member.as_str().unwrap();
        assert!(value.get(member).is_some(), "{name} has no {member}");
    }
    for (member, value) in value.as_object().into_iter().flatten() {
        let place = format!("{at}/properties/{member}");
        assert!(
            schemas[of].pointer(&place).is_some(),
            "{name} may not have {member}"
        );
        fits(schemas, of, &place, value, &format!("{name}.{member}"));
    }
    for item in value.as_array().into_iter().flatten() {
        fits(schemas, of, &format!("{at}/items"), item, name);
    }
}

/// Gauges in two units count alike whatever the units are, and one unit is left as it is.
#[test]
fn mixed_units_are_scaled_to_comparable_size() {
    let mut stored = Stored::new(0);
    let header = stored.model.header().clone();
    let mut rows = header.gauges().into_iter().cloned().collect::<Vec<_>>();
    let scales = |rows: &[hertzforge_article_model::header::ChannelRow], h: &[C64]| {
        unit_scales(&rows.iter().collect::<Vec<_>>(), 2, h).unwrap()
    };
    assert_eq!(scales(&rows, &stored.h), [1.0; 3]);
    rows[2].units = "N".into();
    let plain = scales(&rows, &stored.h);
    assert_eq!(plain[0], plain[1]);
    // The same gauge in a unit a thousandth of the size reads the same once scaled.
    let before = scaled(&stored.h, 2, &plain);
    let power = |g: usize| -> f64 {
        let rows = before.as_chunks::<2>().0.iter().skip(g).step_by(3);
        rows.flatten().map(|x| x.norm_sqr()).sum()
    };
    assert!((power(2) - (power(0) + power(1)) / 2.0).abs() < 1e-9 * power(2));
    stored.h = stored.changed(|_, g| C64::new(if g == 2 { 1e3 } else { 1.0 }, 0.0));
    let after = scaled(&stored.h, 2, &scales(&rows, &stored.h));
    for (a, b) in after.iter().zip(&before) {
        assert!((a - b).norm() <= 1e-9 * b.norm(), "{a} {b}");
    }
    // A line that was not formed does not reach the scale.
    let mut holed = stored.h.clone();
    holed[..6].fill(C64::new(f64::NAN, 0.0));
    assert!(scales(&rows, &holed).iter().all(|s| s.is_finite()));
}
