//! The check against responses made from known modes: 2 drives, 3 gauges, 20 to 2000 Hz, with
//! seeded noise of the size a burst of [`AVERAGES`] averages has at a stated coherence.
//!
//! Each test prints what it read; `cargo test -- --nocapture` shows it.

use hertzforge_article_model::check::*;
use hertzforge_article_model::header::{ChannelRow, Role};
use num_complex::Complex64;
use std::f64::consts::PI;

const G: usize = 3;
const D: usize = 2;
const AVERAGES: f64 = 38.0;
const SAMPLE_S: f64 = 1.0 / 8192.0;
const COHERENCE: f64 = 0.998;

#[derive(Clone, Copy)]
struct Mode {
    f: f64,
    z: f64,
    gauges: [f64; G],
    drives: [f64; D],
}

const fn mode(f: f64, z: f64, gauges: [f64; G], drives: [f64; D]) -> Mode {
    Mode {
        f,
        z,
        gauges,
        drives,
    }
}

const MODES: [Mode; 6] = [
    mode(80.0, 0.02, [1.0, 0.8, 0.6], [1.0, 0.7]),
    mode(190.0, 0.015, [0.7, -0.9, 0.5], [0.8, -0.9]),
    mode(370.0, 0.012, [-0.6, 0.5, 1.0], [0.9, 0.6]),
    mode(640.0, 0.012, [0.9, 0.7, -0.8], [-0.7, 1.0]),
    mode(1050.0, 0.01, [0.8, -0.6, 0.7], [1.0, 0.5]),
    mode(1620.0, 0.01, [-0.5, 1.0, 0.8], [0.6, -1.0]),
];

/// SplitMix64 and Box-Muller: the same noise on every machine.
struct Noise(u64);

impl Noise {
    fn uniform(&mut self) -> f64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
    }

    /// Complex Gaussian with `E |x|^2 = 1`.
    fn complex(&mut self) -> Complex64 {
        let r = (-(1.0 - self.uniform()).ln()).sqrt();
        Complex64::from_polar(r, 2.0 * PI * self.uniform())
    }
}

fn freqs() -> Vec<f64> {
    (20..=2000).map(f64::from).collect()
}

/// Acceleration per volt: `-f^2 / (f_r^2 - f^2 + 2 j z f_r f)` for each mode.
fn response(modes: &[Mode]) -> Vec<Complex64> {
    let mut h = Vec::new();
    for f in freqs() {
        for g in 0..G {
            for d in 0..D {
                h.push(
                    modes
                        .iter()
                        .map(|m| {
                            let den = Complex64::new(m.f * m.f - f * f, 2.0 * m.z * m.f * f);
                            -f * f * m.gauges[g] * m.drives[d] / den
                        })
                        .sum(),
                );
            }
        }
    }
    h
}

/// The error an H1 estimate has at this coherence, spread evenly over each gauge's row.
fn noisy(h: &[Complex64], coherence: f64, averages: f64, seed: u64) -> Vec<Complex64> {
    let mut noise = Noise(seed);
    let mut out = h.to_vec();
    for row in out.as_chunks_mut::<D>().0 {
        let power: f64 = row.iter().map(|x| x.norm_sqr()).sum();
        let each = (power * (1.0 - coherence) / (coherence * (averages - D as f64))).sqrt();
        row.iter_mut().for_each(|x| *x += noise.complex() * each);
    }
    out
}

#[derive(Clone)]
struct Case {
    freqs: Vec<f64>,
    stored: Vec<Complex64>,
    measured: Vec<Complex64>,
    coherence: Vec<f64>,
    averages: f64,
    resonances: Vec<Resonance>,
    gates: Gates,
    setup: SetupState,
}

impl Case {
    /// The stored modes against `now`, each with its own noise.
    fn new(now: &[Mode]) -> Self {
        Self::seeded(now, COHERENCE, 1)
    }

    fn seeded(now: &[Mode], coherence: f64, seed: u64) -> Self {
        let freqs = freqs();
        Self {
            stored: noisy(&response(&MODES), coherence, AVERAGES, 1000 + seed),
            measured: noisy(&response(now), coherence, AVERAGES, 2000 + seed),
            coherence: vec![coherence; freqs.len() * G],
            freqs,
            averages: AVERAGES,
            resonances: table(&MODES),
            gates: Gates::default(),
            setup: SetupState::Same,
        }
    }

    fn input(&self) -> CheckInput<'_> {
        CheckInput {
            gauges: G,
            drives: D,
            freqs_hz: &self.freqs,
            stored: &self.stored,
            measured: &self.measured,
            burst: Uncertainty {
                coherence: &self.coherence,
                averages: self.averages,
            },
            stored_uncertainty: None,
            directions: None,
            conditions: None,
            resonances: &self.resonances,
            gates: self.gates,
            setup: self.setup,
            sample_s: SAMPLE_S,
        }
    }

    fn check(&self, name: &str) -> Check {
        show(name, check(&self.input()).unwrap())
    }

    /// Multiplies the measured elements `pick(line, gauge, drive)` gives a factor for.
    fn scale(&mut self, pick: impl Fn(usize, usize, usize) -> Complex64) {
        for (at, h) in self.measured.iter_mut().enumerate() {
            *h *= pick(at / (G * D), at / D % G, at % D);
        }
    }
}

fn table(modes: &[Mode]) -> Vec<Resonance> {
    modes
        .iter()
        .zip(1..)
        .map(|(m, mode)| Resonance {
            mode,
            f_hz: m.f,
            damping_ratio: m.z,
            error_hz: None,
        })
        .collect()
}

fn show(name: &str, c: Check) -> Check {
    if let Some(r) = &c.reading {
        println!(
            "{name}: {:?} whole {:.4} worst {:.4} at {} noise {:.4} significant {:.4} delay {:.3e} strength {:.4} {:?}",
            c.verdict,
            r.whole_band_median,
            r.worst_third_octave.value,
            r.worst_third_octave.center_hz,
            c.worst_band_noise.unwrap(),
            r.significant_line_fraction,
            c.delay.unwrap().fitted_s,
            c.delay.unwrap().strength,
            c.extent,
        );
        for g in &c.gauges {
            println!("    {g:?}");
        }
        println!("    {:?}", c.alarms);
        for s in &r.resonance_shifts {
            println!(
                "    mode {} {:+.3} % {:+.3} bandwidths {:+.2} dB damping {:.4} to {:.4} moved {}",
                s.mode,
                s.shift_percent,
                s.shift_bandwidths,
                s.peak_change_db.unwrap(),
                s.damping_before.unwrap(),
                s.damping_after.unwrap(),
                s.moved.unwrap()
            );
        }
    }
    for f in &c.sorting {
        println!("    {f:?}");
    }
    c
}

fn reading(c: &Check) -> &Reading {
    c.reading.as_ref().unwrap()
}

fn moved(by: impl Fn(usize) -> f64) -> Vec<Mode> {
    let mut now = MODES.to_vec();
    for (k, m) in now.iter_mut().enumerate() {
        m.f *= 1.0 + by(k);
    }
    now
}

fn modes_moved(c: &Check) -> Vec<u32> {
    c.sorting
        .iter()
        .filter(|f| f.pattern == Pattern::ResonanceMoved)
        .flat_map(|f| f.modes.clone())
        .collect()
}

#[test]
fn an_unchanged_article_reads_current() {
    for seed in 1..=20 {
        let c = Case::seeded(&MODES, COHERENCE, seed).check("unchanged");
        assert_eq!(c.verdict, Verdict::Current);
        assert!(reading(&c).worst_third_octave.value < 0.6 * c.gates.current_below);
        assert!(reading(&c).significant_line_fraction < 0.03);
        assert_eq!(reading(&c).resonance_shifts.len(), MODES.len());
        assert!(c.sorting.is_empty());
        assert_eq!(c.extent, Extent::Nowhere);
        assert_eq!(reading(&c).method, "response_change/1");
        assert_eq!(c.alarms, Alarms::default());
        for g in &c.gauges {
            assert!(!g.is_change && g.judged == 1.0, "{g:?}");
            assert!(g.worst.as_ref().unwrap().value < 0.6 * c.gates.current_below);
        }
        assert!(reading(&c).resonances_appeared.is_empty());
        assert!(reading(&c).resonances_gone.is_empty());
    }
}

/// The names a ledger entry is written with are the schema's, all of them and no others.
#[test]
fn the_names_are_the_ledgers() {
    let schema = include_str!("../../../schema/model-ledger.schema.json");
    let listed = |member: &str| -> Vec<String> {
        let at = schema
            .find(&format!("\"{member}\": {{\"enum\": ["))
            .unwrap();
        let list = &schema[at..][..schema[at..].find(']').unwrap()];
        let list = &list[list.find('[').unwrap() + 1..];
        list.split(',')
            .map(|name| name.trim().trim_matches('"').to_string())
            .collect()
    };
    fn name(of: impl serde::Serialize) -> String {
        serde_json::to_value(of).unwrap().as_str().unwrap().into()
    }
    let patterns = [
        Pattern::ResonanceMoved,
        Pattern::ResonanceAppeared,
        Pattern::ResonanceGone,
        Pattern::DampingChanged,
        Pattern::CommonGain,
        Pattern::OneGauge,
        Pattern::LowFrequencyDisagreement,
        Pattern::DelayChanged,
        Pattern::GaugeMissing,
        Pattern::GaugeSaturated,
        Pattern::CoherenceLost,
        Pattern::Unsorted,
        Pattern::GaugeNotJudged,
        Pattern::OverPrediction,
        Pattern::LimitReached,
    ];
    assert_eq!(patterns.map(name).to_vec(), listed("pattern"));
    let verdicts = [
        Verdict::Current,
        Verdict::Drifted,
        Verdict::Changed,
        Verdict::NotJudgedSetup,
        Verdict::NotJudgedBurst,
        Verdict::ComparedOnly,
    ];
    assert_eq!(verdicts.map(name).to_vec(), listed("verdict"));
}

#[test]
fn noise_alone_is_never_sorted_as_a_change() {
    for coherence in [0.98, 0.9, 0.6] {
        for seed in 1..=8 {
            let c = Case::seeded(&MODES, coherence, seed).check("noise alone");
            assert!(c.sorting.is_empty(), "{coherence} {seed}");
            assert!(matches!(
                c.verdict,
                Verdict::Current | Verdict::NotJudgedBurst
            ));
        }
    }
}

#[test]
fn a_shift_noise_alone_could_make_is_not_a_move() {
    // Weakly coherent averages of one article: the fits scatter by more than they say.
    let mut far = 0.0f64;
    for coherence in [0.5, 0.35, 0.25] {
        for seed in 1..=20 {
            let c = Case::seeded(&MODES, coherence, seed).check("weak coherence");
            for s in &reading(&c).resonance_shifts {
                far = far.max(s.shift_percent.abs());
                assert_eq!(s.moved, Some(false), "{coherence} {seed} {s:?}");
            }
        }
    }
    assert!(
        far > 0.1,
        "no fit scattered: the test sees nothing ({far} %)"
    );
}

#[test]
fn identical_noiseless_responses_read_zero() {
    let mut case = Case::new(&MODES);
    case.stored = response(&MODES);
    case.measured = case.stored.clone();
    case.coherence.fill(1.0);
    let c = case.check("identical");
    assert_eq!(c.verdict, Verdict::Current);
    assert!(reading(&c).worst_third_octave.value < 1e-6);
    assert_eq!(reading(&c).significant_line_fraction, 0.0);
    for (s, m) in reading(&c).resonance_shifts.iter().zip(&MODES) {
        assert!((s.f_before_hz / m.f - 1.0).abs() < 1e-4, "{s:?}");
        assert!(
            (s.damping_before.unwrap() / m.z - 1.0).abs() < 0.02,
            "{s:?}"
        );
    }
}

#[test]
fn a_pure_delay_is_not_a_change_of_the_article() {
    for delay in [1.3e-3, -4.0e-4] {
        let mut case = Case::new(&MODES);
        let freqs = case.freqs.clone();
        case.scale(|b, _, _| Complex64::from_polar(1.0, -2.0 * PI * freqs[b] * delay));
        let c = case.check("delay");
        assert_eq!(c.verdict, Verdict::Current);
        assert!((c.delay.unwrap().fitted_s - delay).abs() < 1e-6);
        assert!(c.delay.unwrap().strength > 0.99);
        assert_eq!(c.sorting.len(), 1);
        assert_eq!(c.sorting[0].pattern, Pattern::DelayChanged);
        assert_eq!(c.sorting[0].delay_change_s, Some(c.delay.unwrap().fitted_s));
    }
}

/// Two runs line drive and response up to a whole sample each. An untouched article then read a
/// changed front end beside every reading of a model from another module.
#[test]
fn a_delay_of_one_sample_is_not_told_as_a_change_and_one_past_it_is() {
    let of = |samples: f64| {
        let mut case = Case::new(&MODES);
        let freqs = case.freqs.clone();
        let delay = samples * SAMPLE_S;
        case.scale(|b, _, _| Complex64::from_polar(1.0, -2.0 * PI * freqs[b] * delay));
        let c = case.check("delay in samples");
        assert_eq!(c.verdict, Verdict::Current);
        let fitted = c.delay.unwrap().fitted_s;
        assert!(
            (fitted - delay).abs() < 0.01 * SAMPLE_S,
            "taken out all the same"
        );
        c.sorting.len()
    };
    for samples in [-1.0, 0.5, 1.0] {
        assert_eq!(of(samples), 0, "{samples}");
    }
    for samples in [-1.5, 1.1, 2.0] {
        assert_eq!(of(samples), 1, "{samples}");
    }
}

#[test]
fn every_resonance_moved_one_percent_reads_changed() {
    for by in [0.01, -0.01] {
        let c = Case::new(&moved(|_| by)).check("all 1 %");
        assert_eq!(c.verdict, Verdict::Changed);
        assert_eq!(modes_moved(&c), [1, 2, 3, 4, 5, 6]);
        assert_eq!(c.sorting.len(), 6, "only the resonances");
        assert_eq!(c.extent, Extent::Everywhere);
        for s in &reading(&c).resonance_shifts {
            assert!((s.shift_percent - 100.0 * by).abs() < 0.1, "{s:?}");
        }
    }
}

/// Why the worst band drives the verdict: the whole band's median would pass this article.
#[test]
fn one_resonance_moved_two_percent_reads_changed_at_its_band() {
    let c = Case::new(&moved(|k| if k == 3 { -0.02 } else { 0.0 })).check("one 2 %");
    let r = reading(&c);
    assert_eq!(c.verdict, Verdict::Changed);
    assert!(r.whole_band_median < c.gates.current_below);
    assert!(r.worst_third_octave.value > c.gates.changed_above);
    assert_eq!(r.worst_third_octave.center_hz, 630.0);
    assert_eq!(modes_moved(&c), [4]);
    let s = &r.resonance_shifts[3];
    assert!((s.shift_percent + 2.0).abs() < 0.1);
    assert!((s.shift_bandwidths + 2.0 / 2.4).abs() < 0.05);
}

fn row(channel: u32) -> ChannelRow {
    ChannelRow {
        channel,
        label: format!("Channel {channel}"),
        node: None,
        direction: None,
        role: Role::Control,
        quantity: None,
        units: "g".into(),
        polarity: None,
        sensor: None,
        sensitivity: None,
    }
}

/// The fourth resonance, which every gauge sees faintly: a hundredth of what the others make.
fn faint(by: f64) -> Case {
    let with = |by: f64| {
        let mut modes = MODES.to_vec();
        modes[3].gauges = modes[3].gauges.map(|g| 0.01 * g);
        modes[3].f *= 1.0 + by;
        modes
    };
    let mut case = Case::seeded(&with(by), 0.998, 1);
    case.stored = noisy(&response(&with(0.0)), 0.998, AVERAGES, 1001);
    case
}

/// The gates judge how much of the response changed, and a mode every gauge sees faintly makes
/// little of it. That it moved is a change of the article all the same.
#[test]
fn a_faint_resonance_that_moved_is_never_current() {
    let case = faint(-0.02);
    let c = case.check("faint, 2 %");
    let r = reading(&c);
    assert!(r.worst_third_octave.value < c.gates.current_below, "{r:?}");
    assert_eq!(r.resonance_shifts[3].moved, Some(true));
    assert_eq!(c.verdict, Verdict::Drifted);
    assert_eq!(modes_moved(&c), [4]);
    assert_eq!(c.alarms, Alarms::default());
    // The reading alone does not hold the errors the model states, so it may be either.
    assert_eq!(c.gates.judge(r), Verdict::Current);
    assert!(c.gates.gives(r, Verdict::Drifted) && c.gates.gives(r, Verdict::Current));
    assert!(!c.gates.gives(r, Verdict::Changed));
    // What decided is the resonance, by its number and its shift.
    let rows: Vec<ChannelRow> = (1..=(G + D) as u32).map(row).collect();
    let (gauges, drives) = rows.split_at(G);
    let (gauges, drives): (Vec<_>, Vec<_>) = (gauges.iter().collect(), drives.iter().collect());
    let d = c.judgment(&gauges, &drives).unwrap().decided().unwrap();
    assert_eq!(d.by, DecidedBy::ResonanceMoved);
    let at = d.resonance.unwrap();
    assert_eq!(at.mode, 4);
    assert!((at.shift_percent + 2.0).abs() < 0.1, "{at:?}");
    // Nothing moved, nothing read.
    let c = faint(0.0).check("faint, unchanged");
    assert_eq!(c.verdict, Verdict::Current);
    assert!(!c.gates.gives(reading(&c), Verdict::Drifted));
}

/// A shift inside what the model says its own readings can tell is none.
#[test]
fn a_shift_under_the_models_own_error_leaves_the_verdict() {
    let shift_hz = 0.02 * MODES[3].f;
    let limit = |error_hz: f64| {
        let mut case = faint(-0.02);
        case.resonances[3].error_hz = Some(error_hz);
        case.check("faint, 2 %, with a stated error").verdict
    };
    let told = shift_hz / (TOLD_ERRORS * 2f64.sqrt());
    assert_eq!(limit(0.8 * told), Verdict::Drifted);
    assert_eq!(limit(1.2 * told), Verdict::Current);
}

/// A shift past the lines first fitted is followed, and is not one resonance lost and one new.
#[test]
fn a_resonance_that_moved_far_is_still_the_same_one() {
    let c = Case::new(&moved(|k| if k == 4 { -0.07 } else { 0.0 })).check("one 7 %");
    assert_eq!(c.verdict, Verdict::Changed);
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(modes_moved(&c), [5]);
    let s = &reading(&c).resonance_shifts[4];
    assert!((s.shift_percent + 7.0).abs() < 0.1, "{s:?}");
}

#[test]
fn a_shift_of_three_tenths_of_a_percent_reads_between() {
    let c = Case::new(&moved(|_| 0.003)).check("all 0.3 %");
    assert_eq!(c.verdict, Verdict::Drifted);
    assert!(!modes_moved(&c).is_empty());
}

#[test]
fn doubled_damping_is_amplitude_without_frequency() {
    let mut now = MODES;
    now[2].z *= 2.0;
    let c = Case::new(&now).check("damping doubled");
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::DampingChanged);
    assert_eq!(c.sorting[0].modes, [3]);
    let s = &reading(&c).resonance_shifts[2];
    assert_eq!(s.moved, Some(false));
    assert!((s.peak_change_db.unwrap() + 6.0).abs() < 1.0);
    assert!((s.damping_after.unwrap() / s.damping_before.unwrap() - 2.0).abs() < 0.2);
    assert_eq!(c.sorting[0].gain_change_db, s.peak_change_db);
}

#[test]
fn one_gauges_gain_is_sorted_to_that_gauge() {
    let mut case = Case::new(&MODES);
    case.scale(|_, g, _| if g == 1 { 1.1.into() } else { 1.0.into() });
    let c = case.check("one gauge");
    assert_eq!(c.extent, Extent::OneGauge { gauge: 1 });
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::OneGauge);
    assert_eq!(c.sorting[0].gauges, [1]);
    assert!((c.sorting[0].gain_change_db.unwrap() - 0.828).abs() < 0.03);
}

/// Gauge 2 answers with a small fraction of what the others do, and its gain changed: the
/// ratio over all the gauges hardly sees it.
fn quiet_gauge(size: f64, gain: f64) -> Case {
    let mut case = Case::new(&MODES);
    let at_gauge = |at: usize| at / D % G == 2;
    for (at, h) in case.stored.iter_mut().enumerate() {
        *h *= if at_gauge(at) { size } else { 1.0 };
    }
    case.scale(|_, g, _| {
        if g == 2 {
            (size * gain).into()
        } else {
            1.0.into()
        }
    });
    case
}

#[test]
fn a_quiet_gauge_that_changed_is_never_current() {
    for (size, gain) in [(0.03, 2.0), (0.01, -1.0)] {
        // A model stored from a test has no resonance table.
        let mut case = quiet_gauge(size, gain);
        case.resonances.clear();
        let c = case.check("quiet gauge");
        // The whole reading alone would pass it.
        assert!(reading(&c).worst_third_octave.value < c.gates.current_below);
        assert!(reading(&c).resonances_gone.is_empty());
        assert_eq!(c.sorting.len(), 1);
        assert_eq!(c.sorting[0].pattern, Pattern::OneGauge);
        assert_eq!(c.sorting[0].gauges, [2]);
        assert_eq!(c.sorting[0].reversed, gain < 0.0);
        assert_eq!(c.verdict, Verdict::Changed);
        assert!(c.alarms.one_gauge && c.alarms.over_upper_gate && !c.alarms.common_gain);
    }
    // With a table it is that gauge and no more: a reversed gauge takes no resonance away.
    for size in [0.01, 1.0] {
        let c = quiet_gauge(size, -1.0).check("gauge reversed");
        assert_eq!(c.verdict, Verdict::Changed);
        assert!(reading(&c).resonances_gone.is_empty(), "{size}");
        assert!(reading(&c).resonances_appeared.is_empty(), "{size}");
        assert_eq!(c.sorting.len(), 1, "{size}: {:?}", c.sorting);
        assert_eq!(c.sorting[0].pattern, Pattern::OneGauge);
        assert!(c.sorting[0].reversed && c.alarms.one_gauge);
    }
    // Nor does one as strong as the rest together make a delay that is nobody's.
    for size in [1.5, 2.0, 3.0] {
        let c = quiet_gauge(size, -1.0).check("strong gauge reversed");
        assert!(
            c.delay.unwrap().fitted_s.abs() < 1e-6,
            "{size}: {:?}",
            c.delay
        );
        assert_eq!(c.sorting.len(), 1, "{size}: {:?}", c.sorting);
        assert_eq!(c.sorting[0].gauges, [2], "{size}");
    }
    // Between the gates it is drifted, with the same finding.
    let c = quiet_gauge(0.03, 1.08).check("quiet gauge, 8 percent");
    assert_eq!(c.verdict, Verdict::Drifted);
    assert_eq!(c.sorting[0].pattern, Pattern::OneGauge);
    assert!(c.alarms.one_gauge && !c.alarms.over_upper_gate);
    // Quiet and unchanged is still current.
    assert_eq!(
        quiet_gauge(0.03, 1.0).check("quiet").verdict,
        Verdict::Current
    );
}

/// The article or a gauge changes while the burst plays: its averages hold some of each, and the
/// coherence falls. Whatever is made of it, it is not current, from a quarter of the burst on.
#[test]
fn a_change_in_the_middle_of_a_burst_is_never_current() {
    let with = |gain: f64| {
        let mut m = MODES;
        m.iter_mut().for_each(|m| m.gauges[2] *= gain);
        m.to_vec()
    };
    let cases = [
        ("a gauge dies", with(0.0)),
        ("a gauge is turned", with(-1.0)),
        ("a gauge doubles", with(2.0)),
        (
            "a resonance moves",
            moved(|k| if k == 2 { -0.03 } else { 0.0 }),
        ),
    ];
    let before = response(&MODES);
    for (name, now) in cases {
        let after = response(&now);
        for share in [0.25, 0.5, 0.75] {
            let mut case = Case::new(&MODES);
            let mut mean = Vec::new();
            for (a, b) in before.iter().zip(&after) {
                mean.push(a * (1.0 - share) + b * share);
            }
            for (row, c) in case.coherence.iter_mut().enumerate() {
                let at = row * D..(row + 1) * D;
                let power =
                    |h: &[Complex64]| h[at.clone()].iter().map(|x| x.norm_sqr()).sum::<f64>();
                let all = (1.0 - share) * power(&before) + share * power(&after);
                *c = COHERENCE * power(&mean) / all;
            }
            case.measured = noisy(&mean, COHERENCE, AVERAGES, 7);
            for resonances in [table(&MODES), Vec::new()] {
                case.resonances = resonances;
                let c = case.check(&format!("{name}, {share} of the burst"));
                assert_ne!(c.verdict, Verdict::Current, "{name}, {share}");
            }
        }
    }
}

/// Two quiet gauges that changed are neither one gauge's fault nor current.
#[test]
fn two_quiet_gauges_that_changed_are_named() {
    let mut case = Case::new(&MODES);
    let size = [1.0, 0.01, 0.01];
    for (at, h) in case.stored.iter_mut().enumerate() {
        *h *= size[at / D % G];
    }
    let freqs = case.freqs.clone();
    case.scale(|b, g, _| match freqs[b] < 45.0 {
        true => size[g].into(),
        false => (size[g] * [1.0, 2.0, 0.5][g]).into(),
    });
    let c = case.check("two quiet gauges");
    assert!(reading(&c).worst_third_octave.value < c.gates.current_below);
    assert_eq!(c.verdict, Verdict::Changed);
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::Unsorted);
    assert_eq!(c.sorting[0].gauges, [1, 2]);
    assert!(c.alarms.over_upper_gate && !c.alarms.one_gauge);
}

/// A gauge that cannot be judged on half of the lines keeps the check from Current, and is named.
#[test]
fn a_gauge_judged_on_too_few_lines_is_never_current() {
    let not_judged = |c: &Check| {
        assert!(reading(c).worst_third_octave.value < c.gates.current_below);
        assert_eq!(c.verdict, Verdict::Drifted);
        assert_eq!(c.sorting.len(), 1);
        assert_eq!(c.sorting[0].pattern, Pattern::GaugeNotJudged);
        assert_eq!(c.sorting[0].gauges, [2]);
        assert!(c.gauges[2].judged < 0.5 && !c.gauges[2].is_change);
    };
    // Its stored response covers a part of the lines.
    for (share, enough) in [(0.45, false), (0.55, true)] {
        let mut case = Case::new(&MODES);
        let some = (share * case.freqs.len() as f64) as usize;
        for (at, h) in case.stored.iter_mut().enumerate() {
            if at / D % G == 2 && at / (G * D) >= some {
                *h = Complex64::default();
                case.measured[at] = Complex64::default();
            }
        }
        let c = case.check("part of the lines");
        if enough {
            assert_eq!(c.verdict, Verdict::Current);
            assert!(c.sorting.is_empty());
        } else {
            not_judged(&c);
        }
    }
    // It is quiet, and its noise is what the gate would call a change.
    let mut case = quiet_gauge(0.03, 1.0);
    let clean = response(&MODES);
    for (h, seed) in [(&mut case.stored, 11), (&mut case.measured, 12)] {
        let loud = noisy(&clean, 0.8, AVERAGES, seed);
        for (at, h) in h.iter_mut().enumerate().filter(|(at, _)| at / D % G == 2) {
            *h = loud[at] * 0.03;
        }
    }
    case.coherence
        .iter_mut()
        .skip(2)
        .step_by(G)
        .for_each(|c| *c = 0.8);
    not_judged(&case.check("quiet and noisy"));
}

/// Nothing is judged on another setup, and what a person must look at is said all the same.
#[test]
fn the_alarms_do_not_depend_on_the_setup() {
    let common = {
        let mut case = Case::new(&MODES);
        case.scale(|_, _, _| 1.07.into());
        case
    };
    // A new resonance, too small to bring a band to the upper gate.
    let mut more = MODES.to_vec();
    more.push(mode(820.0, 0.01, [0.8, 0.5, 0.9], [0.9, 0.7]));
    let mut appeared = Case::new(&more);
    appeared.gates = Gates {
        current_below: 50.0,
        changed_above: 100.0,
        basis: GateBasis::Repeat,
    };
    let resonance = Alarms {
        resonance: true,
        ..Alarms::default()
    };
    let alarms = |over_upper_gate, common_gain, one_gauge| Alarms {
        over_upper_gate,
        common_gain,
        one_gauge,
        resonance: false,
    };
    for (case, expected) in [
        (Case::new(&MODES), alarms(false, false, false)),
        (Case::new(&moved(|_| 0.01)), alarms(true, false, false)),
        (common, alarms(false, true, false)),
        (quiet_gauge(0.03, 1.08), alarms(false, false, true)),
        (quiet_gauge(0.01, -1.0), alarms(true, false, true)),
        (appeared, resonance),
    ] {
        let mut own = case.clone();
        own.setup = SetupState::Same;
        let would_read = own.check("on the model's own setup").verdict;
        for setup in [
            SetupState::Same,
            SetupState::Remounted,
            SetupState::OtherUnit,
            SetupState::Partial,
        ] {
            let mut case = case.clone();
            case.setup = setup;
            let c = case.check("alarms");
            assert_eq!(c.alarms, expected, "{setup:?}");
            assert_eq!(c.alarms.any(), expected != Alarms::default());
            // What it would have read is said on any setup, and a change is always an alarm.
            assert_eq!(c.if_same, would_read, "{setup:?}");
            assert!(c.alarms.any() || c.if_same != Verdict::Changed);
            assert_eq!(
                c.verdict == Verdict::ComparedOnly,
                setup != SetupState::Same
            );
        }
    }
}

#[test]
fn every_gauge_scaled_alike_is_the_input() {
    for gain in [1.2, -1.0] {
        let mut case = Case::new(&MODES);
        case.scale(|_, _, _| gain.into());
        let c = case.check("common gain");
        assert_eq!(c.verdict, Verdict::NotJudgedSetup);
        assert_eq!(c.sorting.len(), 1);
        assert_eq!(c.sorting[0].pattern, Pattern::CommonGain);
        assert_eq!(c.sorting[0].gauges, [0, 1, 2]);
        let db = 20.0 * f64::abs(gain).log10();
        assert!((c.sorting[0].gain_change_db.unwrap() - db).abs() < 0.05);
        assert_eq!(c.sorting[0].reversed, gain < 0.0);
    }
    // The same gain with a resonance moved is not the input alone.
    let mut case = Case::new(&moved(|k| if k == 3 { -0.02 } else { 0.0 }));
    case.scale(|_, _, _| 1.2.into());
    let c = case.check("common gain and a shift");
    assert_eq!(c.verdict, Verdict::Changed);
    assert_eq!(modes_moved(&c), [4]);
}

#[test]
fn one_drives_gain_is_sorted_to_that_drive() {
    let mut case = Case::new(&MODES);
    case.scale(|_, _, d| if d == 1 { 1.2.into() } else { 1.0.into() });
    let c = case.check("one drive");
    assert_eq!(c.verdict, Verdict::NotJudgedSetup);
    assert_eq!(c.extent, Extent::OneDrive { drive: 1 });
    assert_eq!(c.sorting[0].pattern, Pattern::CommonGain);
    assert!((c.sorting[0].gain_change_db.unwrap() - 1.584).abs() < 0.05);
}

/// A drive that makes little of the response hides its own gain in the reading over every gauge. The
/// gauges by themselves show it. A limit, kept here so that a change of it is seen: the extent names
/// the drive, and the sorting does not call the change a gain.
#[test]
fn a_weak_drives_gain_shows_at_the_gauges_and_is_not_sorted_as_a_gain() {
    let mut case = Case::new(&MODES);
    let weak = 0.02;
    // A model stored from a test has no resonance table.
    case.resonances.clear();
    // The drive is weak before the noise is added, so the coherence is the weak drive's too.
    let with = |gain: f64, seed: u64| {
        let mut h = response(&MODES);
        h.iter_mut().skip(1).step_by(D).for_each(|x| *x *= gain);
        noisy(&h, COHERENCE, AVERAGES, seed)
    };
    case.stored = with(weak, 5001);
    case.measured = with(weak, 9001);
    let c = case.check("weak drive unchanged");
    assert_eq!(c.verdict, Verdict::Current);
    assert!(!c.alarms.any());
    case.measured = with(2.0 * weak, 9001);
    let c = case.check("weak drive doubled");
    assert_eq!(c.verdict, Verdict::Changed);
    assert_eq!(c.extent, Extent::OneDrive { drive: 1 });
    assert_eq!(c.sorting[0].pattern, Pattern::Unsorted);
    assert!(c.alarms.over_upper_gate && !c.alarms.common_gain);
}

/// A limit of the measure, kept here so that a change of it is seen: over one measured direction
/// the noise is of one number a line, and a third octave of few lines passes the lower gate by
/// noise alone about one time in a hundred at a coherence of 0.98. It reads Drifted at one gauge,
/// which holds a run and never passes a change.
#[test]
fn noise_over_one_direction_can_read_as_one_gauge_drifted() {
    let alone = |seed: u64| {
        let mut h = response(&MODES);
        h.iter_mut()
            .skip(1)
            .step_by(D)
            .for_each(|x| *x = 0.0.into());
        let mut h = noisy(&h, 0.98, AVERAGES, seed);
        h.iter_mut()
            .skip(1)
            .step_by(D)
            .for_each(|x| *x = 0.0.into());
        h
    };
    let mask: Vec<bool> = freqs().iter().flat_map(|_| [true, false]).collect();
    // Of 300 seeds, 96, 106, 214 and 238 read so and the others read Current.
    for (seed, verdict) in [(95, Verdict::Current), (96, Verdict::Drifted)] {
        let mut case = Case::seeded(&MODES, 0.98, seed);
        case.resonances.clear();
        case.stored = alone(5000 + seed);
        case.measured = alone(9000 + seed);
        let input = CheckInput {
            directions: Some(Directions {
                measured: &mask,
                vectors: None,
            }),
            ..case.input()
        };
        let c = show("one direction", check(&input).unwrap());
        assert_eq!(c.verdict, verdict, "{seed}");
        assert_eq!(c.alarms.one_gauge, verdict == Verdict::Drifted, "{seed}");
        assert!(!c.alarms.over_upper_gate);
    }
}

#[test]
fn gauges_that_disagree_below_the_first_resonance_are_named() {
    let mut case = Case::new(&MODES);
    let freqs = case.freqs.clone();
    case.scale(|b, g, _| match (freqs[b] < 45.0, g) {
        (true, 0) => 1.3.into(),
        (true, 2) => 0.7.into(),
        _ => 1.0.into(),
    });
    let c = case.check("low frequency");
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::LowFrequencyDisagreement);
    assert_eq!(c.sorting[0].gauges, [0, 2]);
    assert!(matches!(c.extent, Extent::OneBand { .. }));
}

#[test]
fn a_new_resonance_and_a_lost_one_read_changed() {
    let mut more = MODES.to_vec();
    more.push(mode(820.0, 0.01, [0.8, 0.5, 0.9], [0.9, 0.7]));
    // Changed whatever the worst band reads: no gate passes a resonance that came or went.
    let gates = Gates {
        current_below: 50.0,
        changed_above: 100.0,
        basis: GateBasis::Repeat,
    };
    let mut case = Case::new(&more);
    case.gates = gates;
    let c = case.check("appeared");
    assert_eq!(c.verdict, Verdict::Changed);
    let r = reading(&c);
    assert_eq!(r.resonances_appeared.len(), 1);
    assert!((r.resonances_appeared[0].f_hz - 820.0).abs() < 1.0);
    assert!((r.resonances_appeared[0].damping_ratio.unwrap() - 0.01).abs() < 0.001);
    assert!(r.resonances_gone.is_empty());
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::ResonanceAppeared);

    let mut fewer = MODES.to_vec();
    fewer.remove(2);
    let mut case = Case::new(&fewer);
    case.gates = gates;
    let c = case.check("gone");
    assert_eq!(c.verdict, Verdict::Changed);
    let r = reading(&c);
    let gone = ResonanceGone {
        mode: Some(3),
        f_hz: 370.0,
    };
    assert_eq!(r.resonances_gone, [gone]);
    assert!(r.resonances_appeared.is_empty());
    assert_eq!(r.resonance_shifts.len(), 5);
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::ResonanceGone);
    assert_eq!(c.sorting[0].modes, [3]);

    // A model stored from a test has no table: the one that is gone is found and not numbered.
    case.resonances.clear();
    let c = case.check("gone, no table");
    assert_eq!(c.verdict, Verdict::Changed);
    assert!(c.alarms.resonance);
    let r = reading(&c);
    assert_eq!(r.resonances_gone.len(), 1);
    assert_eq!(r.resonances_gone[0].mode, None);
    assert!((r.resonances_gone[0].f_hz - 370.0).abs() < 1.0);
    assert!(r.resonances_appeared.is_empty());
    assert_eq!(c.sorting.len(), 1);
    assert_eq!(c.sorting[0].pattern, Pattern::ResonanceGone);
    assert!(c.sorting[0].modes.is_empty());
}

#[test]
fn a_poor_burst_is_not_judged() {
    let c = Case::seeded(&MODES, 0.3, 1).check("coherence 0.3");
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
    // Coherent enough to read, and still too noisy to tell from the gate.
    let c = Case::seeded(&MODES, 0.9, 1).check("coherence 0.9");
    assert!(reading(&c).worst_third_octave.value > c.gates.current_below);
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
    for averages in [6.0, 1.0] {
        let mut case = Case::new(&MODES);
        case.averages = averages;
        assert_eq!(case.check("cut short").verdict, Verdict::NotJudgedBurst);
    }
}

/// `case` with the lines of `hz` measured at a coherence of 0.8, where noise alone reads over the
/// lower gate, at the gauges `at`.
fn loud(case: Case, now: &[Mode], hz: std::ops::RangeInclusive<f64>, at: &[usize]) -> Case {
    louder(case, now, hz, at, 0.8, 77)
}

/// The same at another coherence, with noise of its own.
fn louder(
    mut case: Case,
    now: &[Mode],
    hz: std::ops::RangeInclusive<f64>,
    at: &[usize],
    coherence: f64,
    seed: u64,
) -> Case {
    let poor = noisy(&response(now), coherence, AVERAGES, seed);
    for (line, f) in case.freqs.iter().enumerate() {
        for &g in at.iter().filter(|_| hz.contains(f)) {
            let row = line * G + g;
            case.coherence[row] = coherence;
            let row = row * D..(row + 1) * D;
            case.measured[row.clone()].copy_from_slice(&poor[row]);
        }
    }
    case
}

const ALL: [usize; G] = [0, 1, 2];

/// The centers of the bands the check named, with the resonances in them.
fn aside(c: &Check) -> Vec<(f64, Vec<u32>)> {
    let bands = reading(c).bands_not_judged.iter().flatten();
    let each = bands.map(|b| (b.center_hz, b.modes.clone().unwrap_or_default()));
    each.collect()
}

#[test]
fn a_noisy_band_with_no_resonance_is_set_aside_and_named() {
    let c = loud(Case::new(&MODES), &MODES, 36.0..=44.0, &ALL).check("noise at 40 Hz");
    assert_eq!(c.verdict, Verdict::Current);
    assert_eq!(aside(&c), [(40.0, vec![])]);
    // The worst band is of those that were judged.
    let r = reading(&c);
    assert!(r.worst_third_octave.value < c.gates.current_below);
    assert_eq!(
        r.bands_words().unwrap(),
        "the 40 Hz band could not be judged: noise alone could make it"
    );
    // With no table it cannot be said that the band holds no resonance.
    let mut case = loud(Case::new(&MODES), &MODES, 36.0..=44.0, &ALL);
    case.resonances.clear();
    assert_eq!(case.check("no table").verdict, Verdict::NotJudgedBurst);
}

#[test]
fn a_noisy_band_that_holds_a_resonance_leaves_the_check_not_judged() {
    let c = loud(Case::new(&MODES), &MODES, 71.0..=89.0, &ALL).check("noise at 80 Hz");
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
    assert_eq!(aside(&c), [(80.0, vec![1])]);
    assert_eq!(
        reading(&c).bands_words().unwrap(),
        "the 80 Hz band could not be judged: noise alone could make it, and resonance 1 is in it"
    );
    // A resonance next to the band, within its half-power bandwidth of the edge.
    let mut now = MODES;
    now[0].f = 90.5;
    let mut case = Case::new(&now);
    case.stored = noisy(&response(&now), COHERENCE, AVERAGES, 1001);
    case.resonances = table(&now);
    let c = loud(case, &now, 71.0..=89.0, &ALL).check("noise below 90.5 Hz");
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
    assert_eq!(aside(&c), [(80.0, vec![1])]);
}

/// At one gauge that sees the resonance, though all of them together do not show the noise.
#[test]
fn a_gauges_noisy_band_that_holds_a_resonance_it_sees_leaves_the_check_not_judged() {
    let seen = |size: f64| {
        let mut now = MODES;
        now.iter_mut().for_each(|m| m.gauges[2] *= size);
        let mut case = Case::new(&now);
        case.stored = noisy(&response(&now), COHERENCE, AVERAGES, 1001);
        loud(case, &now, 71.0..=89.0, &[2]).check("one gauge")
    };
    let c = seen(0.3);
    assert!(!reading(&c)
        .bands_not_judged
        .iter()
        .flatten()
        .any(|b| b.whole));
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
    assert_eq!(c.gauges[2].set_aside[0].modes, [1]);
    // It hardly answers there, and the other gauges judge the resonance.
    let c = seen(0.03);
    assert_eq!(c.verdict, Verdict::Current);
    assert_eq!(c.gauges[2].set_aside.len(), 1);
    assert!(c.gauges[2].set_aside[0].modes.is_empty());
}

#[test]
fn more_than_one_noisy_band_in_five_leaves_the_check_not_judged() {
    // Ten bands and no resonance the model names in any that is noisy.
    let few = |to: f64| {
        let mut case = loud(Case::new(&MODES), &MODES, 20.0..=to, &ALL);
        case.resonances.retain(|r| r.f_hz > 600.0);
        case.check("noise from the lowest line")
    };
    let (some, many) = (few(56.0), few(140.0));
    let bands = some.gauges[0].bands as f64;
    let share = |c: &Check| aside(c).len() as f64 / bands;
    assert!(
        share(&some) > 0.1 && share(&some) <= MOST_SET_ASIDE,
        "{:?}",
        aside(&some)
    );
    assert_eq!(some.verdict, Verdict::Current);
    assert!(
        share(&many) > MOST_SET_ASIDE && share(&many) < 0.5,
        "{:?}",
        aside(&many)
    );
    assert!(aside(&many).iter().all(|(_, modes)| modes.is_empty()));
    assert_eq!(many.verdict, Verdict::NotJudgedBurst);
}

/// Resonance 1 moved in the noise and resonance 4 where the check can judge: the drift there says
/// nothing of the one that cannot be seen.
#[test]
fn a_noisy_band_that_holds_a_resonance_is_not_judged_whatever_drifted_elsewhere() {
    let noise_at_80 = |by: f64, seed: u64| {
        let now = moved(|k| match k {
            0 => 0.01,
            3 => by,
            _ => 0.0,
        });
        let case = Case::seeded(&now, COHERENCE, 1 + seed);
        louder(case, &now, 71.0..=89.0, &ALL, 0.8, 700 + seed).check("noise at 80 Hz")
    };
    let mut hidden = 0;
    for seed in 0..30 {
        let c = noise_at_80(0.003, seed);
        assert!(aside(&c).contains(&(80.0, vec![1])), "{seed}");
        // One gauge by itself may read the move over its noise and over the upper gate.
        let own = c.gauges.iter().filter_map(|g| g.worst.as_ref());
        if own.map(|w| w.value).any(|v| v > c.gates.changed_above) {
            assert_eq!(c.verdict, Verdict::Changed, "{seed}");
        } else {
            assert_eq!(c.verdict, Verdict::NotJudgedBurst, "{seed}");
            hidden += 1;
        }
        assert_eq!(noise_at_80(0.02, seed).verdict, Verdict::Changed, "{seed}");
    }
    assert!(hidden >= 25, "the noise hid the move in {hidden} of 30");
}

#[test]
fn more_than_one_noisy_band_in_five_is_not_judged_whatever_drifted_elsewhere() {
    let mostly_noise = |by: f64, seed: u64| {
        let now = moved(|k| if k == 3 { by } else { 0.0 });
        let case = Case::seeded(&now, COHERENCE, 1 + seed);
        louder(case, &now, 20.0..=500.0, &ALL, 0.6, 700 + seed)
    };
    for seed in 0..30 {
        let mut case = mostly_noise(0.003, seed);
        // With the table, and with only the resonances above the noise in it.
        assert_eq!(case.check("a drift").verdict, Verdict::NotJudgedBurst);
        case.resonances.retain(|r| r.f_hz > 600.0);
        let c = case.check("a drift, and no resonance in the noise");
        assert!(aside(&c).iter().all(|(_, modes)| modes.is_empty()));
        assert_eq!(c.verdict, Verdict::NotJudgedBurst, "{seed}");
        let c = mostly_noise(0.02, seed).check("a change");
        assert_eq!(c.verdict, Verdict::Changed, "{seed}");
    }
    // In noise from end to end no band is judged, and what the worst reads is not a change.
    let c = louder(Case::new(&MODES), &MODES, 20.0..=2000.0, &ALL, 0.6, 700).check("all noise");
    assert!(reading(&c).worst_third_octave.value > c.gates.changed_above);
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
}

/// Lines 4 Hz apart end one band at 444 Hz and begin the next at 448, and the edge between them is
/// at 446.7.
#[test]
fn a_resonance_between_the_lines_of_two_noisy_bands_is_in_one_of_them() {
    let mut now = MODES;
    (now[2].f, now[2].z) = (446.0, 0.002);
    let mut case = Case::new(&now);
    case.stored = noisy(&response(&now), COHERENCE, AVERAGES, 1001);
    case.resonances = table(&now);
    let mut case = loud(case, &now, 356.0..=560.0, &ALL);
    let keep = |per_line: usize| move |at: &usize| (20 + at / per_line).is_multiple_of(4);
    let thin = |h: &[Complex64]| -> Vec<Complex64> {
        (0..h.len()).filter(keep(G * D)).map(|at| h[at]).collect()
    };
    (case.stored, case.measured) = (thin(&case.stored), thin(&case.measured));
    let rows = (0..case.coherence.len()).filter(keep(G));
    case.coherence = rows.map(|at| case.coherence[at]).collect();
    case.freqs.retain(|f| f % 4.0 == 0.0);
    let c = case.check("a resonance between the lines");
    // Its half-power bandwidth reaches over the edge.
    assert_eq!(aside(&c), [(400.0, vec![3]), (500.0, vec![3])]);
    assert_eq!(c.verdict, Verdict::NotJudgedBurst);
}

/// A change where the check can judge reads as it does with no noise elsewhere, and one where it
/// cannot is not seen: the band is named.
#[test]
fn a_change_is_told_beside_a_band_set_aside_and_named_when_it_is_in_one() {
    for (by, verdict) in [(0.003, Verdict::Drifted), (0.02, Verdict::Changed)] {
        let now = moved(|k| if k == 3 { by } else { 0.0 });
        let quiet = Case::new(&now).check("changed");
        let c = loud(Case::new(&now), &now, 36.0..=44.0, &ALL).check("changed, and noise");
        assert_eq!((quiet.verdict, c.verdict), (verdict, verdict));
        assert_eq!(aside(&c), [(40.0, vec![])]);
        assert_eq!(
            reading(&c).worst_third_octave.center_hz,
            reading(&quiet).worst_third_octave.center_hz
        );
    }
    let mut case = loud(Case::new(&MODES), &MODES, 36.0..=44.0, &ALL);
    case.scale(|line, _, _| {
        if (16..=24).contains(&line) {
            1.1.into()
        } else {
            1.0.into()
        }
    });
    let c = case.check("a change in the noise");
    assert_eq!(c.verdict, Verdict::Current);
    assert_eq!(aside(&c), [(40.0, vec![])]);
}

/// The noise reads more than the change does, and it is not what is left of one with a gain out.
#[test]
fn a_change_smaller_than_the_noise_set_aside_is_not_put_down_to_a_gain() {
    let mut case = loud(Case::new(&MODES), &MODES, 36.0..=44.0, &ALL);
    // The 500 Hz band, between two resonances.
    case.scale(|line, _, _| {
        if (430..=535).contains(&line) {
            1.07.into()
        } else {
            1.0.into()
        }
    });
    let c = case.check("a small change beside the noise");
    let r = reading(&c);
    assert!(r.bands_not_judged.as_ref().unwrap()[0].value > r.worst_third_octave.value);
    assert_eq!(r.worst_third_octave.center_hz, 500.0);
    assert_eq!(c.verdict, Verdict::Drifted);
    assert!(!c.alarms.common_gain);
}

#[test]
fn a_faulty_gauge_is_a_setup_fault() {
    let fault = |c: &Check| {
        assert_eq!(c.verdict, Verdict::NotJudgedSetup);
        assert_eq!(c.sorting.len(), 1);
        assert_eq!(c.sorting[0].gauges, [2]);
        // The other gauges are still read.
        assert!(reading(c).worst_third_octave.value < c.gates.current_below);
        c.sorting[0].pattern
    };
    for dead in [0.0, f64::NAN] {
        let mut case = Case::new(&MODES);
        case.scale(|_, g, _| if g == 2 { dead.into() } else { 1.0.into() });
        let c = case.check("dead");
        assert_eq!(fault(&c), Pattern::GaugeMissing);
        // A setup fault stops a remounted article too.
        case.setup = SetupState::Remounted;
        fault(&case.check("dead, remounted"));
    }
    let mut case = Case::new(&MODES);
    case.coherence
        .iter_mut()
        .skip(2)
        .step_by(G)
        .for_each(|c| *c = 0.2);
    let c = case.check("coherence lost");
    assert_eq!(fault(&c), Pattern::CoherenceLost);

    let case = Case::new(&MODES);
    let conditions = [
        GaugeCondition::Ok,
        GaugeCondition::Ok,
        GaugeCondition::Saturated,
    ];
    let input = CheckInput {
        conditions: Some(&conditions),
        ..case.input()
    };
    let c = check(&input).unwrap();
    assert_eq!(fault(&c), Pattern::GaugeSaturated);
}

#[test]
fn another_setup_is_compared_and_not_judged() {
    let mut case = Case::new(&moved(|_| 0.01));
    let judged = case.check("same");
    for setup in [
        SetupState::Remounted,
        SetupState::OtherUnit,
        SetupState::Partial,
    ] {
        case.setup = setup;
        let c = case.check("compared");
        assert_eq!(c.verdict, Verdict::ComparedOnly);
        assert_eq!(c.reading, judged.reading);
        assert_eq!(c.sorting, judged.sorting);
    }
}

#[test]
fn the_gates_from_a_repeat_are_held_at_both_ends() {
    let gates = |value: f64| {
        gates_from_repeat(&Reading {
            method: METHOD.into(),
            whole_band_median: 0.0,
            worst_third_octave: ThirdOctave {
                center_hz: 100.0,
                value,
            },
            resonance_shifts: Vec::new(),
            resonances_appeared: Vec::new(),
            resonances_gone: Vec::new(),
            significant_line_fraction: 0.0,
            worst_gauge: None,
            gauges_not_judged: None,
            bands_not_judged: None,
        })
    };
    let pair = |g: Gates| (g.current_below, g.changed_above);
    assert_eq!(pair(gates(0.001)), (0.05, 0.10));
    assert_eq!(pair(gates(0.5)), (0.10, 0.20));
    let mid = gates(0.02);
    assert!((mid.current_below - 0.06).abs() < 1e-12);
    assert!((mid.changed_above - 0.14).abs() < 1e-12);
    assert_eq!(mid.basis, GateBasis::Repeat);
    assert_eq!(gates(f64::NAN), Gates::default());
    assert_eq!(pair(Gates::default()), (0.05, 0.10));
    assert_eq!(Gates::default().basis, GateBasis::Floor);
}

#[test]
fn only_the_measured_directions_are_compared() {
    // Drive 1 alone differs, on every line, and the burst did not measure it.
    let mut case = Case::new(&MODES);
    case.scale(|_, _, d| if d == 1 { 1.5.into() } else { 1.0.into() });
    assert_ne!(case.check("no mask").verdict, Verdict::Current);
    // A burst that plays drive 0 alone has the noise of what drive 0 makes.
    for (h, seed) in [(&mut case.stored, 1), (&mut case.measured, 2)] {
        let true_h = response(&MODES);
        let alone: Vec<Complex64> = true_h
            .iter()
            .enumerate()
            .map(|(at, x)| if at % D == 0 { *x } else { 0.0.into() })
            .collect();
        let alone = noisy(&alone, COHERENCE, AVERAGES, seed);
        h.iter_mut()
            .step_by(D)
            .zip(alone.iter().step_by(D))
            .for_each(|(h, a)| *h = *a);
    }
    let mask: Vec<bool> = (0..case.freqs.len()).flat_map(|_| [true, false]).collect();
    let input = CheckInput {
        directions: Some(Directions {
            measured: &mask,
            vectors: None,
        }),
        ..case.input()
    };
    let c = show("masked", check(&input).unwrap());
    assert_eq!(c.verdict, Verdict::Current);
    assert!(c.sorting.is_empty());
    assert_eq!(c.extent, Extent::Nowhere);
    assert!(reading(&c).significant_line_fraction < 0.03);

    // The same of a direction that mixes the drives, with complex weights: the response is
    // changed by a multiple of v_1^H, which nothing along v_0 can see.
    let (a, b) = (Complex64::new(0.6, 0.0), Complex64::new(0.0, 0.8));
    let v = [[a, b], [b, a]]; // rows are drives, columns directions
    let mut case = Case::new(&MODES);
    for row in case.measured.as_chunks_mut::<D>().0 {
        let size = row[0].norm() + row[1].norm();
        for (d, h) in row.iter_mut().enumerate() {
            *h += v[d][1].conj() * (0.5 * size);
        }
    }
    let vectors: Vec<Complex64> = case
        .freqs
        .iter()
        .flat_map(|_| [v[0][0], v[0][1], v[1][0], v[1][1]])
        .collect();
    let with = |measured: &[bool]| {
        let input = CheckInput {
            directions: Some(Directions {
                measured,
                vectors: Some(&vectors),
            }),
            ..case.input()
        };
        show("mixed directions", check(&input).unwrap())
    };
    assert_eq!(with(&mask).verdict, Verdict::Current);
    let all = vec![true; mask.len()];
    let full = with(&all);
    assert_ne!(full.verdict, Verdict::Current);
    // The norm over a full set of directions is the norm over the drives.
    let plain = case.check("all drives");
    let (x, y) = (reading(&full), reading(&plain));
    assert!((x.whole_band_median - y.whole_band_median).abs() < 1e-9);
}

/// The significance is checked against estimates made the way a burst makes them: frames of
/// random drive and sensor noise, H1 and multiple coherence from their averages.
#[test]
fn significance_trips_one_time_in_a_hundred_on_noise() {
    const FRAMES: usize = 38;
    let h = response(&MODES);
    let freqs = freqs();
    let mut noise = Noise(7);
    let mut estimate = || {
        let (mut est, mut coherence) = (Vec::new(), Vec::new());
        for line in h.as_chunks::<{ G * D }>().0 {
            let mut dd = [[Complex64::default(); D]; D];
            let mut rd = [[Complex64::default(); D]; G];
            let mut rr = [0.0; G];
            for _ in 0..FRAMES {
                let x: [Complex64; D] = std::array::from_fn(|_| noise.complex());
                for a in 0..D {
                    for b in 0..D {
                        dd[a][b] += x[a] * x[b].conj();
                    }
                }
                for g in 0..G {
                    let row = &line[g * D..][..D];
                    let size: f64 = row.iter().map(|h| h.norm_sqr()).sum();
                    let y = row[0] * x[0] + row[1] * x[1] + noise.complex() * (0.05 * size).sqrt();
                    rr[g] += y.norm_sqr();
                    for d in 0..D {
                        rd[g][d] += y * x[d].conj();
                    }
                }
            }
            let det = dd[0][0] * dd[1][1] - dd[0][1] * dd[1][0];
            for g in 0..G {
                let a = (rd[g][0] * dd[1][1] - rd[g][1] * dd[1][0]) / det;
                let b = (rd[g][1] * dd[0][0] - rd[g][0] * dd[0][1]) / det;
                est.extend([a, b]);
                coherence.push((a * rd[g][0].conj() + b * rd[g][1].conj()).re / rr[g]);
            }
        }
        (est, coherence)
    };
    let mut fraction = 0.0;
    for _ in 0..5 {
        let (stored, c1) = estimate();
        let (measured, c2) = estimate();
        let mut case = Case::new(&MODES);
        case.freqs.clone_from(&freqs);
        (case.stored, case.measured, case.coherence) = (stored, measured, c2);
        case.averages = FRAMES as f64;
        let input = CheckInput {
            stored_uncertainty: Some(Uncertainty {
                coherence: &c1,
                averages: FRAMES as f64,
            }),
            ..case.input()
        };
        let c = show("H1 from frames", check(&input).unwrap());
        // The noise the formula expects is the noise there is.
        let ratio = reading(&c).worst_third_octave.value / c.worst_band_noise.unwrap();
        assert!((0.8..1.3).contains(&ratio), "{ratio}");
        fraction += reading(&c).significant_line_fraction / 5.0;
    }
    println!("mean significant fraction on noise {fraction:.4}");
    assert!((0.003..0.025).contains(&fraction), "{fraction}");
}

#[test]
fn bad_shapes_and_values_are_refused() {
    let case = Case::new(&MODES);
    let good = case.input();
    let err = |input: CheckInput<'_>| check(&input).unwrap_err();
    let empty = CheckInput {
        freqs_hz: &[],
        stored: &[],
        measured: &[],
        ..good
    };
    assert_eq!(err(empty), CheckError::Empty);
    assert_eq!(err(CheckInput { gauges: 0, ..good }), CheckError::Empty);
    assert_eq!(err(CheckInput { drives: 0, ..good }), CheckError::Empty);
    let huge = CheckInput {
        drives: usize::MAX,
        ..good
    };
    assert!(matches!(err(huge), CheckError::Shape { .. }));
    let short = CheckInput {
        measured: &case.measured[1..],
        ..good
    };
    assert_eq!(
        err(short),
        CheckError::Shape {
            what: "measured",
            expected: 1981 * G * D,
            found: 1981 * G * D - 1
        }
    );
    let conditions = [GaugeCondition::Ok];
    let few = CheckInput {
        conditions: Some(&conditions),
        ..good
    };
    assert!(matches!(err(few), CheckError::Shape { .. }));
    let mut freqs = case.freqs.clone();
    freqs[5] = freqs[4];
    let flat = CheckInput {
        freqs_hz: &freqs,
        ..good
    };
    assert_eq!(err(flat), CheckError::Grid { line: 5 });
    let mut stored = case.stored.clone();
    stored[7] = f64::NAN.into();
    let nan = CheckInput {
        stored: &stored,
        ..good
    };
    assert_eq!(
        err(nan),
        CheckError::Value {
            what: "stored",
            index: 7
        }
    );
    let none = vec![false; case.freqs.len() * D];
    let nothing = CheckInput {
        directions: Some(Directions {
            measured: &none,
            vectors: None,
        }),
        ..good
    };
    assert_eq!(err(nothing), CheckError::NothingToCompare);
    // One line is little to compare, and is compared.
    let one = CheckInput {
        freqs_hz: &case.freqs[..1],
        stored: &case.stored[..G * D],
        measured: &case.measured[..G * D],
        burst: Uncertainty {
            coherence: &case.coherence[..G],
            averages: AVERAGES,
        },
        ..good
    };
    assert_eq!(check(&one).unwrap().verdict, Verdict::Current);
}
