//! Native against law file: each law runs both ways over the same synthetic
//! run and the two are held to the same drives and diagnostics (the pilot's
//! acceptance A3: within 1e-12 relative, and a 1 percent parameter change is
//! detected).
//!
//! Needs the law files built by `scripts/build_laws.sh`.

mod common;

use common::*;
use hertzforge_law_host::{DiagnosticKind, Param, ParamValue};
use hertzforge_mimo_laws::{BuiltinMimoLaw, DiagKind, ParamKindDecl, ParamVal, ZeroLaw};
use hertzforge_sdm::law::{MimoControlLaw, MimoInput};

const ZERO: &str = "hertzforge_law_mimo_zero";

/// The bar: the pilot's single-output laws agreed to 1e-15; the MIMO bar in
/// the design is 1e-12 relative.
const PARITY: f64 = 1e-12;

#[test]
fn the_zero_law_file_declares_what_the_native_law_declares() {
    let spec = ZeroLaw::spec();
    let law = load(ZERO);
    let m = law.manifest();
    assert_eq!(m.law.name, spec.name);
    assert_eq!(m.law.version, spec.version);
    assert_eq!(m.law.author, spec.author);
    assert_eq!(m.law.summary, spec.summary);
    assert_eq!(m.shapes, spec.shapes);
    assert_eq!(m.needs, spec.needs);
    assert_eq!(m.law.params.len(), spec.params.len());
    for (p, d) in m.law.params.iter().zip(&spec.params) {
        assert_eq!(p.key, d.key);
        match (&p.kind, &d.kind) {
            (
                hertzforge_law_host::ParamKind::Number(s),
                ParamKindDecl::Number {
                    default, min, max, ..
                },
            ) => assert_eq!((s.default, s.min, s.max), (*default, *min, *max)),
            other => panic!("{other:?}"),
        }
    }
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

#[test]
fn the_zero_law_agrees_native_and_as_a_law_file_at_both_sizes() {
    for (nc, nd, seed) in [(3, 2, 11u64), (6, 4, 12)] {
        let s = Synthetic::random(seed, nc, nd, 64);
        let mut native = ZeroLaw::with_params(&s.setup, &[]).expect("builds");
        let mut file = wasm_law(ZERO, &s.setup, &[]);
        let p = parity(&mut native, &mut file, &s, 10);
        println!("zero law {nc} x {nd}: {p:?}");
        assert_eq!(p.loops, 11);
        assert_eq!(p.drive, 0.0);
        assert_eq!(p.drive_scale, 0.0, "the zero law drives nothing");
        assert!(p.diagnostics <= PARITY, "{nc} x {nd}: {p:?}");
    }
}

#[test]
fn a_one_percent_parameter_change_is_detected() {
    let s = Synthetic::random(13, 3, 2, 64);
    let mut native =
        ZeroLaw::with_params(&s.setup, &[("gain", ParamVal::Number(1.0))]).expect("builds");
    let mut file = wasm_law(
        ZERO,
        &s.setup,
        &[Param::new("gain", ParamValue::Number(1.01))],
    );
    let p = parity(&mut native, &mut file, &s, 3);
    println!("zero law, gain 1.00 against 1.01: {p:?}");
    assert!(
        p.diagnostics > 1e3 * PARITY,
        "a 1% change was not seen: {p:?}"
    );
}

// -------------------------------------------------------------------------
// The built-in laws
// -------------------------------------------------------------------------

use hertzforge_mimo_laws::BuiltinMimo;

/// The law file of each built-in law.
fn file_of(law: BuiltinMimo) -> &'static str {
    match law {
        BuiltinMimo::PseudoInverse => "hertzforge_law_mimo_pinv",
        BuiltinMimo::OpenLoop => "hertzforge_law_mimo_open_loop",
        BuiltinMimo::ShapeConstrained => "hertzforge_law_mimo_shape",
        BuiltinMimo::BuzzMatched => "hertzforge_law_mimo_buzz",
        BuiltinMimo::MinimumDrive => "hertzforge_law_mimo_min_drive",
        BuiltinMimo::BandAverage => "hertzforge_law_mimo_band_average",
        BuiltinMimo::Independent => "hertzforge_law_mimo_independent",
        BuiltinMimo::NearlyIndependent => "hertzforge_law_mimo_nearly_independent",
        BuiltinMimo::BroydenCongruence => "hertzforge_law_mimo_broyden_congruence",
        BuiltinMimo::LCurveTikhonov => "hertzforge_law_mimo_lcurve_tikhonov",
        BuiltinMimo::OptimalDiagonal => "hertzforge_law_mimo_optimal_diagonal",
    }
}

/// Each law's parameters away from their defaults, and a 1 percent change of
/// one of them that moves the drive.
/// Parameter values by key.
type Given = Vec<(&'static str, ParamVal)>;
/// A parameter and two values 1 percent apart.
type OnePercent = (&'static str, f64, f64);

fn non_default(law: BuiltinMimo) -> (Given, OnePercent) {
    let num = ParamVal::Number;
    let choice = |s: &str| ParamVal::Choice(s.into());
    match law {
        BuiltinMimo::PseudoInverse => (
            vec![
                ("regularization", choice("tikhonov")),
                ("regularization_amount", num(1e-2)),
                ("convergence", num(0.8)),
                ("cap_up_db", num(2.0)),
                ("cap_down_db", num(4.0)),
                ("rank_tolerance", num(1e-4)),
                ("weighting", choice("reference")),
            ],
            ("convergence", 0.5, 0.505),
        ),
        BuiltinMimo::OpenLoop => (
            vec![
                ("regularization", choice("tikhonov")),
                ("regularization_amount", num(1e-2)),
                ("weighting", choice("reference")),
            ],
            ("regularization_amount", 0.1, 0.101),
        ),
        BuiltinMimo::ShapeConstrained => (
            vec![
                ("selection", choice("count")),
                ("shapes", ParamVal::Integer(1)),
                ("convergence", num(0.7)),
            ],
            ("convergence", 0.5, 0.505),
        ),
        BuiltinMimo::BuzzMatched => (
            vec![("coherence_floor", num(0.3)), ("convergence", num(0.9))],
            ("convergence", 0.5, 0.505),
        ),
        BuiltinMimo::MinimumDrive => (
            vec![
                ("tradeoff", choice("fixed")),
                ("tradeoff_value", num(0.1)),
                ("shortfall_db", num(1.0)),
                ("residual", choice("absolute")),
                ("convergence", num(0.7)),
            ],
            ("convergence", 0.5, 0.505),
        ),
        BuiltinMimo::BandAverage => (
            vec![
                ("oct_order", ParamVal::Integer(3)),
                ("kappa_rule", choice("knee")),
                ("drive_reduction", num(0.3)),
                ("cross_terms", choice("reference")),
            ],
            ("gain_correction_rate", 0.25, 0.2525),
        ),
        BuiltinMimo::Independent => (
            vec![
                ("regularization_constant", num(0.05)),
                ("negative_floor", num(0.01)),
                ("limit_up_percent", num(50.0)),
                ("limit_down_percent", num(50.0)),
                ("convergence", num(0.7)),
                ("solve", choice("set_to_zero")),
                // Off by default in this law.
                ("solve_weighting", choice("target")),
            ],
            ("convergence", 0.5, 0.505),
        ),
        BuiltinMimo::NearlyIndependent => (
            vec![
                ("regularization_constant", num(0.05)),
                ("convergence", num(0.8)),
                ("solve", choice("set_to_zero")),
                ("solve_weighting", choice("none")),
                ("exact_tolerance", num(1e-6)),
                ("level_set", ParamVal::Toggle(false)),
                ("loop", choice("open")),
            ],
            ("regularization_constant", 0.01, 0.0101),
        ),
        BuiltinMimo::BroydenCongruence => (
            vec![
                ("regularization", choice("tikhonov")),
                ("regularization_amount", num(1e-2)),
                ("max_drive_coherence", num(0.9)),
                ("start_cap", ParamVal::Toggle(true)),
                ("start_cap_db", num(-6.0)),
                ("convergence", num(0.7)),
                ("max_step_db", num(2.0)),
                ("ridge", num(0.2)),
                ("resonance_sensitivity", num(1.0)),
                ("resonance_halfwidth_oct", num(0.5)),
                ("resonance_min_gain", num(0.2)),
                ("ceiling_db", num(6.0)),
                ("broyden_gain", num(0.4)),
                ("coherence_power", num(2.0)),
                ("model_anchor", num(0.1)),
                ("min_du_db", num(0.1)),
                ("split_level", ParamVal::Toggle(false)),
                ("base_on_command", ParamVal::Toggle(false)),
                ("realize_tol_db", num(1.0)),
                ("phase_steering", ParamVal::Toggle(false)),
                ("max_phase_step_deg", num(10.0)),
                ("effective_averages", num(19.0)),
            ],
            ("broyden_gain", 0.5, 0.505),
        ),
        BuiltinMimo::LCurveTikhonov => (
            vec![
                ("cross_terms", choice("buzz")),
                ("coherence_floor", num(0.3)),
            ],
            ("coherence_floor", 0.3, 0.303),
        ),
        BuiltinMimo::OptimalDiagonal => (
            vec![
                ("handoff", ParamVal::Toggle(false)),
                ("drive_price", num(3.0)),
                ("max_drive_coherence", num(0.8)),
            ],
            ("drive_price", 1.0, 1.01),
        ),
    }
}

fn host_param(key: &str, v: &ParamVal) -> Param {
    Param::new(
        key,
        match v {
            ParamVal::Number(x) => ParamValue::Number(*x),
            ParamVal::Integer(x) => ParamValue::Integer(*x),
            ParamVal::Toggle(x) => ParamValue::Toggle(*x),
            ParamVal::Choice(x) => ParamValue::Choice(x.clone()),
        },
    )
}

/// A synthetic run where the closed-loop laws have work to do: the 64-line
/// random plant, the estimate 5 percent off it.
fn run_for_parity(seed: u64, nc: usize, nd: usize) -> Synthetic {
    let mut s = Synthetic::random(seed, nc, nd, 64);
    s.frf = perturbed(&s.plant, seed, 0.05);
    s
}

#[test]
fn every_built_in_law_agrees_native_and_as_a_law_file() {
    let mut worst = 0.0f64;
    for law in BuiltinMimo::ALL {
        for (nc, nd, seed) in [(3, 2, 21u64), (6, 4, 22)] {
            let s = run_for_parity(seed, nc, nd);
            for (label, given) in [
                ("defaults", Vec::new()),
                ("non-default", non_default(law).0),
            ] {
                let resolved = law.spec().resolve(&given).expect("valid parameters");
                let mut native = law.build(&s.setup, &resolved).expect("builds natively");
                let params: Vec<Param> = given.iter().map(|(k, v)| host_param(k, v)).collect();
                let mut file = wasm_law(file_of(law), &s.setup, &params);
                let p = parity(native.as_mut(), &mut file, &s, 10);
                println!("{law:?} {nc} x {nd} {label}: {p:?}");
                assert!(p.drive_scale > 0.0, "{law:?}: nothing was driven");
                let direct = matches!(law, BuiltinMimo::BandAverage) && label == "defaults";
                let bar = if direct { DIRECT_SOLVE_PARITY } else { PARITY };
                assert!(p.drive <= bar, "{law:?} {nc} x {nd} {label}: drive {p:?}");
                assert!(p.diagnostics <= bar, "{law:?} {nc} x {nd} {label}: {p:?}");
                worst = worst.max(p.drive).max(p.diagnostics);
            }
        }
    }
    println!("worst relative difference, native against law file, every law: {worst:.3e}");
}

/// Long enough for every range to be handed to the Broyden congruence law, on an estimate far
/// enough off for that to happen.
#[test]
fn the_optimal_diagonal_law_agrees_through_its_handoff() {
    let law = BuiltinMimo::OptimalDiagonal;
    let mut s = run_for_parity(23, 6, 4);
    // One control answers half as strongly as the estimate says.
    for line in 0..s.setup.lines {
        for d in 0..4 {
            s.plant.set(line, 0, d, s.plant.get(line, 0, d) * 0.5);
        }
    }
    let resolved = law.spec().resolve(&[]).expect("valid parameters");
    let mut native = law.build(&s.setup, &resolved).expect("builds natively");
    let run = closed_loop(native.as_mut(), &s, 30);
    assert_eq!(run.scalar(19, "ranges_with_broyden"), 0.0);
    assert!(run.scalar(30, "ranges_with_broyden") > 0.0);
    let mut native = law.build(&s.setup, &resolved).expect("builds natively");
    let mut file = wasm_law(file_of(law), &s.setup, &[]);
    let p = parity(native.as_mut(), &mut file, &s, 30);
    println!("{law:?} through its handoff: {p:?}");
    assert!(p.drive <= PARITY && p.diagnostics <= PARITY, "{p:?}");
}

#[test]
fn a_one_percent_change_of_each_laws_parameter_is_detected() {
    for law in BuiltinMimo::ALL {
        let (base, (key, a, b)) = non_default(law);
        let s = run_for_parity(31, 6, 4);
        let with = |v: f64| -> Vec<(&str, ParamVal)> {
            let mut p: Vec<(&str, ParamVal)> =
                base.iter().filter(|(k, _)| *k != key).cloned().collect();
            p.push((key, ParamVal::Number(v)));
            p
        };
        let resolved = law.spec().resolve(&with(a)).expect("valid");
        let mut native = law.build(&s.setup, &resolved).expect("builds");
        let params: Vec<Param> = with(b).iter().map(|(k, v)| host_param(k, v)).collect();
        let mut file = wasm_law(file_of(law), &s.setup, &params);
        let p = parity(native.as_mut(), &mut file, &s, 5);
        println!("{law:?}, {key} {a} against {b}: {p:?}");
        assert!(
            p.drive > 1e3 * PARITY,
            "{law:?}: a 1% change of {key} was not seen: {p:?}"
        );
    }
}

/// With the FRF updated during the run the law file is handed each loop's spectra by
/// a call of its own, and must follow them as the native law does; a file that
/// dropped them would hold the identification's FRF, 20 percent off here.
#[test]
fn every_law_file_follows_the_frf_updates_the_native_law_follows() {
    for law in BuiltinMimo::ALL {
        let mut s = run_for_parity(41, 6, 4);
        s.frf = perturbed(&s.plant, 41, 0.2);
        let given = [("frf_updates", ParamVal::Integer(3))];
        let resolved = law.spec().resolve(&given).expect("valid");
        let mut native = law.build(&s.setup, &resolved).expect("builds");
        let mut held = law.build(&s.setup, &resolved).expect("builds");
        let params: Vec<Param> = given.iter().map(|(k, v)| host_param(k, v)).collect();
        let mut file = wasm_law(file_of(law), &s.setup, &params);
        assert_eq!(native.needs(), file.needs(), "{law:?}");
        assert!(file.needs().contains(&MimoInput::LoopSpectra), "{law:?}");
        let needs = native.needs().to_vec();
        let mut response = s.sysid_response.clone();
        let mut last = s.sysid_drive.clone();
        let (mut worst, mut moved) = (0.0f64, 0.0f64);
        for l in 0..=6u64 {
            let csd = cross(&s.plant, &last);
            let inputs = s.inputs(&response, &last, &csd, l, &needs);
            let mut without = inputs.clone();
            without.loop_spectra = None;
            let (a, b, c) = if l == 0 {
                (
                    native.seed(&inputs),
                    file.seed(&inputs),
                    held.seed(&without),
                )
            } else {
                (
                    native.iterate(&inputs),
                    file.iterate(&inputs),
                    held.iterate(&without),
                )
            };
            let (a, b, c) = (a.expect("native"), b.expect("law file"), c.expect("held"));
            for line in 0..s.setup.lines {
                worst = worst.max(line_rel(&a.drive, &b.drive, line));
                moved = moved.max(line_rel(&a.drive, &c.drive, line));
            }
            worst = worst.max(diag_rel(&a, &b));
            last = a.drive;
            response = s.respond(&last, l + 1);
            let (y, x) = (s.sysid_response.clone(), s.sysid_drive.clone());
            s.measure(&y, &x);
        }
        println!("{law:?}, updated: file {worst:.2e}, held {moved:.2e}");
        assert!(worst <= PARITY, "{law:?}: {worst:e}");
        assert!(
            moved > 1e-3,
            "{law:?} did not follow the updates: {moved:e}"
        );
    }
}
