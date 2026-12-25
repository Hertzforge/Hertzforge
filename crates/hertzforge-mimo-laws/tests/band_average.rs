//! The band-average law on the MIMO law boundary: what it declares, what it
//! reports, where its buzz cross terms come from, and that its law file runs as
//! the native law does.
//!
//! The law's own arithmetic is tested in `hertzforge-law-band-average-math`, and
//! against the Python law it is a port of by that crate's `parity` example. The
//! law-file tests need the law files built by `scripts/build_laws.sh`.

mod common;

use common::*;
use hertzforge_law_band_average_math::{BandAverage, Frame, Params};
use hertzforge_law_host::{DiagnosticKind, Param, ParamValue};
use hertzforge_mimo_laws::{
    BandAverageLaw, BuiltinMimoLaw, DiagKind, ParamVal, PseudoInverseLaw, WithFrfUpdate,
};
use hertzforge_sdm::law::{DiagnosticData, MimoControlLaw};
use hertzforge_sdm::{HermitianStack, C64};

const FILE: &str = "hertzforge_law_mimo_band_average";

/// Native against the law file: the bar the built-in laws are held to.
const PARITY: f64 = 1e-12;

fn synthetic(seed: u64) -> Synthetic {
    Synthetic::random(seed, 6, 4, 256)
}

fn scalar(run: &Run, l: usize, key: &str) -> f64 {
    match &run.outputs[l]
        .diagnostics
        .iter()
        .find(|d| d.key == key)
        .unwrap_or_else(|| panic!("{key} is reported"))
        .data
    {
        DiagnosticData::Scalar(x) => *x,
        other => panic!("{key} is {other:?}"),
    }
}

fn cross_terms(option: &str) -> (&'static str, ParamVal) {
    ("cross_terms", ParamVal::Choice(option.into()))
}

/// Every declared diagnostic is reported once each loop, in its declared layout,
/// finite; the threshold is set on the band's lines and nowhere else, and on none in
/// the direct cross-term solve, which has no threshold; and the gain correction moves
/// once the response has been measured.
#[test]
fn the_law_reports_the_diagnostics_it_declares() {
    for (cross, has_threshold) in [("off", true), ("reference", false)] {
        reports_what_it_declares(cross, has_threshold);
    }
}

fn reports_what_it_declares(cross: &str, has_threshold: bool) {
    let s = synthetic(21);
    let (lines, nc) = (s.setup.lines, s.setup.controls);
    let mut law = BandAverageLaw::with_params(&s.setup, &[cross_terms(cross)]).expect("builds");
    assert_eq!(law.needs(), BandAverageLaw::spec().needs.as_slice());
    let run = closed_loop(&mut law, &s, 4);
    let declared = BandAverageLaw::spec().diagnostics;
    for (l, out) in run.outputs.iter().enumerate() {
        assert_eq!(out.diagnostics.len(), declared.len(), "loop {l}");
        for d in &declared {
            let got = out
                .diagnostics
                .iter()
                .find(|v| v.key == d.key)
                .unwrap_or_else(|| panic!("loop {l}: {} is reported", d.key));
            let values = match (&got.data, d.kind) {
                (DiagnosticData::Scalar(x), DiagKind::Scalar) => vec![*x],
                (DiagnosticData::PerLine(v), DiagKind::PerLine) => {
                    assert_eq!(v.len(), lines);
                    v.clone()
                }
                (DiagnosticData::PerControlLine(v), DiagKind::PerControlLine) => {
                    assert_eq!(v.len(), lines * nc);
                    v.clone()
                }
                other => panic!("loop {l}: {} is {other:?}", d.key),
            };
            assert!(values.iter().all(|x| x.is_finite()), "loop {l}: {}", d.key);
        }
    }
    let (lo, hi) = s.setup.band;
    let last = run.outputs.last().unwrap();
    let per_line = |key: &str| match &last.diagnostics.iter().find(|d| d.key == key).unwrap().data {
        DiagnosticData::PerLine(v) | DiagnosticData::PerControlLine(v) => v.clone(),
        other => panic!("{other:?}"),
    };
    let threshold = per_line("threshold");
    assert!(
        threshold[lo..hi]
            .iter()
            .all(|&k| if has_threshold { k >= 1.0 } else { k == 0.0 }),
        "in band, cross terms {cross}"
    );
    assert!(threshold[..lo]
        .iter()
        .chain(&threshold[hi..])
        .all(|&k| k == 0.0));
    let gain = per_line("gain_db");
    assert!(
        gain[lo * nc..hi * nc].iter().any(|&g| g != 0.0),
        "the gain moved"
    );
    assert!(gain[..lo * nc].iter().all(|&g| g == 0.0));
    // The seed changes nothing, and nothing is left out or updated on a held FRF.
    assert_eq!(scalar(&run, 0, "correction_db"), 0.0);
    assert!(scalar(&run, 1, "correction_db") > 0.0);
    for key in ["excluded", "held_bands", "capped_bands"] {
        assert_eq!(scalar(&run, 4, key), 0.0, "{key}");
    }
}

/// The law tells the core its bands, so the core can judge it on band error: every
/// line of the controlled band in exactly one band, in order, each band a
/// sixth-octave wide at the default and a whole octave at order 1. A law that
/// controls every line declares none.
#[test]
fn the_law_declares_the_bands_it_controls() {
    let s = synthetic(23);
    let (lo, hi) = s.setup.band;
    let law = BandAverageLaw::with_params(&s.setup, &[]).expect("builds");
    let bands = law.control_bands().expect("a band law declares its bands");
    assert_eq!(bands.first().map(|b| b.0), Some(lo));
    assert_eq!(bands.last().map(|b| b.1), Some(hi));
    for w in bands.windows(2) {
        assert_eq!(w[0].1, w[1].0, "{bands:?}");
    }
    let sixth = 10f64.powf(0.05);
    for &(first, end) in &bands {
        assert!(first < end);
        assert!(((end - 1) as f64) < first as f64 * sixth, "{first}..{end}");
    }
    let octave = BandAverageLaw::with_params(&s.setup, &[("oct_order", ParamVal::Integer(1))])
        .expect("builds")
        .control_bands()
        .expect("bands");
    assert!(
        octave.len() < bands.len(),
        "{} of {}",
        octave.len(),
        bands.len()
    );
    assert_eq!((octave[0].0, octave[octave.len() - 1].1), (lo, hi));

    let lines = PseudoInverseLaw::with_params(&s.setup, &[]).expect("builds");
    assert_eq!(lines.control_bands(), None);
}

/// The law through the shared FRF update, as every caller builds it: while the FRF
/// is held the drive is the law's own, bit for bit, and from the first loop's spectra
/// it follows the plant away from an identification that is wrong by a factor of 2.
#[test]
fn the_law_follows_the_plant_through_the_shared_update() {
    let mut s = synthetic(22);
    s.frf = scaled(&s.plant, C64::new(2.0, 0.0));
    let off = [("gain_correction".to_string(), ParamVal::Toggle(false))];
    let spec = <WithFrfUpdate<BandAverageLaw> as BuiltinMimoLaw>::spec();
    let build = |more: &[(&str, ParamVal)]| {
        let given: Vec<(&str, ParamVal)> = [("gain_correction", ParamVal::Toggle(false))]
            .into_iter()
            .chain(more.iter().cloned())
            .collect();
        let params = spec.resolve(&given).expect("valid");
        <WithFrfUpdate<BandAverageLaw> as BuiltinMimoLaw>::build(&s.setup, &params).expect("builds")
    };
    let mut plain = BandAverageLaw::build(&s.setup, &off).expect("builds");
    let own = closed_loop(&mut plain, &s, 3);
    let mut law = build(&[]);
    let held = closed_loop(&mut law, &s, 3);
    for (a, b) in own.drives().zip(held.drives()) {
        assert_eq!(a.data(), b.data(), "held, the law's drive is its own");
    }
    let mut law = build(&[("frf_updates", ParamVal::Integer(2))]);
    let needs = law.needs().to_vec();
    let mut run = synthetic(22);
    run.frf = s.frf.clone();
    let mut response = run.sysid_response.clone();
    let mut last = run.sysid_drive.clone();
    let level = |g: &HermitianStack| -> f64 { (run_band(&s)).flat_map(|l| g.diagonal(l)).sum() };
    let mut levels = Vec::new();
    for l in 0..=4u64 {
        let csd = cross(&run.plant, &last);
        let inputs = run.inputs(&response, &last, &csd, l, &needs);
        let out = if l == 0 {
            law.seed(&inputs)
        } else {
            law.iterate(&inputs)
        }
        .expect("runs");
        last = out.drive;
        levels.push(level(&last));
        response = run.respond(&last, l + 1);
        // Every drive with some power of its own, so the FRF can be read.
        run.measure(&run.sysid_response.clone(), &run.sysid_drive.clone());
    }
    // The estimate was 2 times the plant, so the drive must grow about 4 times.
    let grew = levels[4] / levels[0];
    assert!(
        (3.0..5.0).contains(&grew),
        "the drive grew {grew} times: {levels:?}"
    );
}

fn run_band(s: &Synthetic) -> std::ops::Range<usize> {
    s.setup.band.0..s.setup.band.1
}

/// At its defaults the law controls to the reference's cross terms where it has some.
/// A reference of autospectra alone asks for no coherence, so the law then runs as it
/// does with cross terms off.
#[test]
fn the_default_controls_to_the_cross_terms_a_reference_has() {
    let mut s = synthetic(26);
    let drive = |s: &Synthetic, cross: Option<&str>| {
        let given: Vec<_> = cross.map(cross_terms).into_iter().collect();
        let mut law = BandAverageLaw::with_params(&s.setup, &given).expect("builds");
        closed_loop(&mut law, s, 2)
            .outputs
            .pop()
            .expect("a loop ran")
            .drive
    };
    let differ = |a: &HermitianStack, b: &HermitianStack| {
        run_band(&s)
            .map(|line| line_rel(a, b, line))
            .fold(0.0f64, f64::max)
    };
    let default = drive(&s, None);
    assert_eq!(default.data(), drive(&s, Some("reference")).data());
    let moved = differ(&default, &drive(&s, Some("off")));
    assert!(moved > 1e-2, "the cross terms moved the drive by {moved:e}");

    let n = s.setup.controls;
    for line in 0..s.setup.lines {
        for r in 0..n {
            for c in r + 1..n {
                s.setup.reference.set(line, r, c, C64::new(0.0, 0.0));
            }
        }
    }
    let alone = drive(&s, None);
    assert!(alone.trace(s.setup.band.0) > 0.0, "nothing was driven");
    assert_eq!(alone.data(), drive(&s, Some("off")).data());
}

/// Buzz cross terms with no coherence floor are the Python law's `use_buzz`: the
/// buzz-test law's reference, fitted band by band, gives the drive the law's own
/// arithmetic gives from the identification response.
#[test]
fn buzz_cross_terms_at_no_floor_are_the_laws_own_buzz() {
    let s = synthetic(23);
    let (lines, nc, nd) = (s.setup.lines, s.setup.controls, s.setup.drives);
    let mut law = BandAverageLaw::with_params(
        &s.setup,
        &[
            ("cross_terms", ParamVal::Choice("buzz".into())),
            ("coherence_floor", ParamVal::Number(0.0)),
        ],
    )
    .expect("builds");
    let run = closed_loop(&mut law, &s, 0);
    let frequencies: Vec<f64> = (0..lines).map(|k| k as f64 * s.setup.df_hz).collect();
    let mut own = BandAverage::new(
        Params {
            df: s.setup.df_hz,
            drive_rms_limit: None,
            use_buzz: true,
            control_to_cross_terms: true,
            ..Params::default()
        },
        lines,
        nc,
        nd,
    );
    let drive = own
        .control(&Frame {
            frequencies: &frequencies,
            specification: Some(&s.setup.reference),
            transfer_function: s.frf.data(),
            sysid_response_cpsd: Some(&s.sysid_response),
            multiple_coherence: None,
            last_response_asd: None,
            last_output_cpsd: None,
        })
        .expect("solves");
    let mut worst: f64 = 0.0;
    for line in s.setup.band.0..s.setup.band.1 {
        let a = full(&run.outputs[0].drive, line);
        let b = &drive[line * nd * nd..(line + 1) * nd * nd];
        let scale = b.iter().map(|x| x.norm_sqr()).sum::<f64>().sqrt();
        let diff = a
            .iter()
            .zip(b)
            .map(|(x, y)| (x - y).norm_sqr())
            .sum::<f64>()
            .sqrt();
        worst = worst.max(diff / scale);
    }
    assert!(worst < 1e-8, "the two differ by {worst:e}");
    // With a floor, pairs under it are left out, and the drive is another.
    let mut floored = BandAverageLaw::with_params(
        &s.setup,
        &[
            ("cross_terms", ParamVal::Choice("buzz".into())),
            ("coherence_floor", ParamVal::Number(0.9)),
        ],
    )
    .expect("builds");
    let other = closed_loop(&mut floored, &s, 0);
    let moved = (s.setup.band.0..s.setup.band.1)
        .map(|line| line_rel(&run.outputs[0].drive, &other.outputs[0].drive, line))
        .fold(0.0f64, f64::max);
    assert!(moved > 1e-3, "a floor of 0.9 moved the drive by {moved:e}");
}

/// The drive RMS limit is off unless it is set: the core holds the ceilings. Set,
/// the law keeps every drive under it.
#[test]
fn the_rms_limit_is_off_until_it_is_set() {
    for cross in ["off", "reference"] {
        the_rms_limit_is_held_once_set(cross);
    }
}

fn the_rms_limit_is_held_once_set(cross: &str) {
    let s = synthetic(24);
    let rms = |drive: &HermitianStack| -> Vec<f64> {
        let mut power = vec![0.0; s.setup.drives];
        for line in s.setup.band.0..s.setup.band.1 {
            for (p, x) in power.iter_mut().zip(drive.diagonal(line)) {
                *p += x * s.setup.df_hz;
            }
        }
        power.iter().map(|p| p.sqrt()).collect()
    };
    let mut free = BandAverageLaw::with_params(&s.setup, &[cross_terms(cross)]).expect("builds");
    let unlimited = rms(&closed_loop(&mut free, &s, 0).outputs[0].drive);
    let top = unlimited.iter().copied().fold(0.0f64, f64::max);
    let limit = 0.7 * top;
    let mut held = BandAverageLaw::with_params(
        &s.setup,
        &[
            cross_terms(cross),
            ("drive_rms_limit", ParamVal::Number(limit)),
        ],
    )
    .expect("builds");
    let limited = rms(&closed_loop(&mut held, &s, 0).outputs[0].drive);
    assert!(top > limit);
    assert!(
        limited.iter().all(|&r| r <= limit * (1.0 + 1e-9)),
        "{limited:?} against {limit}"
    );
}

#[test]
fn the_law_file_declares_what_the_native_law_declares() {
    let spec = <WithFrfUpdate<BandAverageLaw> as BuiltinMimoLaw>::spec();
    let law = load(FILE);
    let m = law.manifest();
    assert_eq!(m.law.name, spec.name);
    assert_eq!(m.law.version, spec.version);
    assert_eq!(m.law.author, spec.author);
    assert_eq!(m.shapes, spec.shapes);
    assert_eq!(m.needs, spec.needs);
    let keys: Vec<&str> = m.law.params.iter().map(|p| p.key.as_str()).collect();
    let want: Vec<&str> = spec.params.iter().map(|p| p.key).collect();
    assert_eq!(keys, want);
    let kinds: Vec<(String, DiagnosticKind)> = m
        .diagnostic_layouts
        .iter()
        .map(|l| (l.key.clone(), l.kind))
        .collect();
    let want: Vec<(String, DiagnosticKind)> = spec
        .diagnostics
        .iter()
        .map(|d| {
            (
                d.key.to_string(),
                match d.kind {
                    DiagKind::Scalar => DiagnosticKind::Scalar,
                    DiagKind::PerLine => DiagnosticKind::PerLine,
                    DiagKind::PerControlLine => DiagnosticKind::PerControlLine,
                    DiagKind::PerDriveLine => DiagnosticKind::PerDriveLine,
                },
            )
        })
        .collect();
    assert_eq!(kinds, want);
}

/// A case's name, its parameters as the native law takes them and as the host does.
type Case = (&'static str, Vec<(&'static str, ParamVal)>, Vec<Param>);

/// The law file runs as the native law does: at its defaults, on the autospectra
/// alone, and with the reference's cross terms, solved directly and by the fit with a
/// drive reduction; and a 1 percent change of the gain correction's rate is seen.
#[test]
fn the_law_agrees_native_and_as_a_law_file() {
    let s = synthetic(25);
    let cases: [Case; 4] = [
        ("defaults", Vec::new(), Vec::new()),
        (
            "autospectra alone",
            vec![cross_terms("off")],
            vec![Param::new("cross_terms", ParamValue::Choice("off".into()))],
        ),
        (
            "cross terms",
            vec![
                ("cross_terms", ParamVal::Choice("reference".into())),
                ("drive_price", ParamVal::Number(0.003)),
            ],
            vec![
                Param::new("cross_terms", ParamValue::Choice("reference".into())),
                Param::new("drive_price", ParamValue::Number(0.003)),
            ],
        ),
        (
            "cross terms by the fit, drive reduction",
            vec![
                ("cross_terms", ParamVal::Choice("reference".into())),
                ("cross_solve", ParamVal::Choice("fit".into())),
                ("drive_reduction", ParamVal::Number(0.3)),
            ],
            vec![
                Param::new("cross_terms", ParamValue::Choice("reference".into())),
                Param::new("cross_solve", ParamValue::Choice("fit".into())),
                Param::new("drive_reduction", ParamValue::Number(0.3)),
            ],
        ),
    ];
    for (name, given, params) in cases {
        let mut native =
            <WithFrfUpdate<BandAverageLaw> as BuiltinMimoLaw>::with_params(&s.setup, &given)
                .expect("builds");
        let mut file = wasm_law(FILE, &s.setup, &params);
        let p = parity(&mut native, &mut file, &s, 4);
        println!("band average, {name}: {p:?}");
        assert_eq!(p.loops, 5);
        assert!(p.drive_scale > 0.0);
        assert!(
            p.drive <= PARITY && p.diagnostics <= PARITY,
            "{name}: {p:?}"
        );
    }
    let mut native = <WithFrfUpdate<BandAverageLaw> as BuiltinMimoLaw>::with_params(
        &s.setup,
        &[("gain_correction_rate", ParamVal::Number(0.25))],
    )
    .expect("builds");
    let mut file = wasm_law(
        FILE,
        &s.setup,
        &[Param::new(
            "gain_correction_rate",
            ParamValue::Number(0.2525),
        )],
    );
    let p = parity(&mut native, &mut file, &s, 3);
    assert!(p.drive > 1e3 * PARITY, "a 1% change was not seen: {p:?}");
}
