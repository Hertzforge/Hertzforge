//! The shared FRF update, against a structure whose FRF is known and an
//! identification that is wrong about it. Every loop here has fewer frames than
//! there are drives, so no loop could give an FRF by itself.

mod common;

use common::{congruence, line_rel, scaled, Rng, Synthetic};
use hertzforge_mimo_laws::{BuiltinMimo, FrfUpdateSettings, FrfUpdater, ParamVal, WithFrfUpdate};
use hertzforge_sdm::law::{
    DiagnosticData, LawError, LoopSpectra, MimoControlLaw, MimoInput, MimoLoopInputs,
    MimoLoopOutputs, MimoShape, Tolerances,
};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

const LINES: usize = 20;
const NC: usize = 5;
const ND: usize = 4;
const FRAMES: usize = 3;
const BAND: (usize, usize) = (2, 18);

fn random(rng: &mut Rng) -> MatrixStack {
    let mut h = MatrixStack::zeros(LINES, NC, ND);
    h.data_mut().iter_mut().for_each(|v| *v = rng.cnormal());
    h
}

/// One loop's spectra: `FRAMES` frames of random drive through `h`. Drives from
/// `silent` on carry nothing.
fn spectra(h: &MatrixStack, rng: &mut Rng, silent: usize) -> LoopSpectra {
    let mut response = HermitianStack::zeros(LINES, NC);
    let mut drive = HermitianStack::zeros(LINES, ND);
    let mut cross = MatrixStack::zeros(LINES, NC, ND);
    let w = 1.0 / FRAMES as f64;
    for l in 0..LINES {
        for _ in 0..FRAMES {
            let v: Vec<C64> = (0..ND)
                .map(|d| {
                    if d < silent {
                        rng.cnormal()
                    } else {
                        C64::new(0.0, 0.0)
                    }
                })
                .collect();
            let y: Vec<C64> = (0..NC)
                .map(|c| (0..ND).map(|d| h.get(l, c, d) * v[d]).sum())
                .collect();
            for r in 0..NC {
                for c in r..NC {
                    let g = response.get(l, r, c) + y[r] * y[c].conj() * w;
                    response.set(l, r, c, g);
                }
                for (d, drive) in v.iter().enumerate() {
                    cross.data_mut()[(l * NC + r) * ND + d] += y[r] * drive.conj() * w;
                }
            }
            for r in 0..ND {
                for c in r..ND {
                    let g = drive.get(l, r, c) + v[r] * v[c].conj() * w;
                    drive.set(l, r, c, g);
                }
            }
        }
    }
    LoopSpectra {
        response,
        response_drive: cross,
        drive,
        frames: FRAMES,
    }
}

/// The largest difference on the band, over the drives in `drives`.
fn apart(a: &MatrixStack, b: &MatrixStack, drives: std::ops::Range<usize>) -> f64 {
    let mut worst = 0.0f64;
    for l in BAND.0..BAND.1 {
        for c in 0..NC {
            for d in drives.clone() {
                worst = worst.max((a.get(l, c, d) - b.get(l, c, d)).norm());
            }
        }
    }
    worst
}

fn mixed(a: &MatrixStack, b: &MatrixStack, share: f64) -> MatrixStack {
    let mut m = a.clone();
    for (x, y) in m.data_mut().iter_mut().zip(b.data()) {
        *x = *x * (1.0 - share) + *y * share;
    }
    m
}

fn settings(updates: u32) -> FrfUpdateSettings {
    FrfUpdateSettings {
        updates,
        min_drive: 0.01,
        max_correlation: 0.99,
    }
}

#[test]
fn the_identifications_frf_is_replaced_evenly_and_is_gone_after_the_set_number_of_loops() {
    let mut rng = Rng::new(1);
    let (identified, structure) = (random(&mut rng), random(&mut rng));
    let mut u = FrfUpdater::new(&identified, BAND, settings(10));
    for k in 1..=12u32 {
        u.update(&spectra(&structure, &mut rng, ND)).unwrap();
        // Two loops of three frames are more frames than drives: the measured
        // part is the structure's FRF from there on.
        if k >= 2 {
            let share = (f64::from(k) / 10.0).min(1.0);
            let want = mixed(&identified, &structure, share);
            let d = apart(u.frf(), &want, 0..ND);
            assert!(d < 1e-6, "loop {k}: {d}");
        }
        assert_eq!(u.coherence().is_some(), k >= 10, "loop {k}");
    }
    assert_eq!(u.updates(), 12);
}

#[test]
fn a_silent_drive_keeps_the_identifications_frf_and_the_others_are_replaced() {
    let mut rng = Rng::new(3);
    let (identified, structure) = (random(&mut rng), random(&mut rng));
    let mut u = FrfUpdater::new(&identified, BAND, settings(5));
    for _ in 0..6 {
        u.update(&spectra(&structure, &mut rng, ND - 1)).unwrap();
    }
    assert!(apart(u.frf(), &structure, 0..ND - 1) < 1e-6);
    assert!(apart(u.frf(), &identified, ND - 1..ND) < 1e-6);
}

#[test]
fn a_structure_that_changes_is_followed() {
    let mut rng = Rng::new(4);
    let (identified, before, after) = (random(&mut rng), random(&mut rng), random(&mut rng));
    let mut u = FrfUpdater::new(&identified, BAND, settings(5));
    for _ in 0..10 {
        u.update(&spectra(&before, &mut rng, ND)).unwrap();
    }
    let start = apart(u.frf(), &after, 0..ND);
    for _ in 0..40 {
        u.update(&spectra(&after, &mut rng, ND)).unwrap();
    }
    let end = apart(u.frf(), &after, 0..ND);
    assert!(end < 1e-3 * start, "{start} then {end}");
}

#[test]
fn a_loop_with_a_value_that_is_not_a_number_is_left_out() {
    let mut rng = Rng::new(5);
    let (identified, structure) = (random(&mut rng), random(&mut rng));
    let mut u = FrfUpdater::new(&identified, BAND, settings(4));
    for _ in 0..3 {
        u.update(&spectra(&structure, &mut rng, ND)).unwrap();
    }
    let was = u.frf().clone();
    let mut bad = spectra(&structure, &mut rng, ND);
    bad.response_drive.data_mut()[BAND.0 * NC * ND] = C64::new(f64::NAN, 0.0);
    u.update(&bad).unwrap();
    assert_eq!(u.updates(), 3);
    assert_eq!(was.data(), u.frf().data());
}

/// A law that asks for one fully coherent drive with the last drive silent.
struct OneShaker;

impl MimoControlLaw for OneShaker {
    fn needs(&self) -> &[MimoInput] {
        &[]
    }

    fn shapes(&self) -> &[MimoShape] {
        &[MimoShape::MoreControlsThanDrives]
    }

    fn seed(&mut self, i: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        self.iterate(i)
    }

    fn iterate(&mut self, i: &MimoLoopInputs<'_>) -> Result<MimoLoopOutputs, LawError> {
        let mut drive = HermitianStack::zeros(LINES, ND);
        for l in i.band.0..i.band.1 {
            for r in 0..ND - 1 {
                for c in r..ND - 1 {
                    drive.set(l, r, c, C64::new(1.0, 0.0));
                }
            }
        }
        Ok(MimoLoopOutputs {
            drive,
            diagnostics: Vec::new(),
        })
    }
}

/// The response power the drive gives through `h`, summed over the controls.
fn power(h: &MatrixStack, g: &HermitianStack, line: usize) -> f64 {
    let y = common::congruence(h, g);
    (0..NC).map(|c| y.get(line, c, c).re).sum()
}

#[test]
fn the_floors_are_scaled_by_the_frf_the_law_used_and_not_the_identifications() {
    let mut rng = Rng::new(6);
    let (identified, structure) = (random(&mut rng), random(&mut rng));
    let mut reference = HermitianStack::zeros(LINES, NC);
    for l in 0..LINES {
        for c in 0..NC {
            reference.set(l, c, c, C64::new(1.0, 0.0));
        }
    }
    let (tolerances, coherence) = (Tolerances::none(LINES, NC), vec![1.0; LINES * NC]);
    let run = |s: FrfUpdateSettings, rng: &mut Rng| {
        let mut law = WithFrfUpdate::new(OneShaker, s);
        let mut out = None;
        for k in 0..6u64 {
            let loop_ = spectra(&structure, rng, ND);
            let inputs = MimoLoopInputs {
                reference: &reference,
                tolerances: &tolerances,
                response: &loop_.response,
                response_dof: 6.0,
                frf: &identified,
                multiple_coherence: &coherence,
                df_hz: 1.0,
                band: BAND,
                loop_index: k,
                last_drive: None,
                response_drive_csd: None,
                sysid_response: None,
                sysid_drive: None,
                sysid_noise: None,
                loop_spectra: (k > 0).then_some(&loop_),
            };
            out = Some(
                if k == 0 {
                    law.seed(&inputs)
                } else {
                    law.iterate(&inputs)
                }
                .unwrap(),
            );
        }
        out.unwrap().drive
    };
    let s = settings(4);
    let off = FrfUpdateSettings {
        min_drive: 0.0,
        max_correlation: 1.0,
        ..s
    };
    let (held, asked) = (run(s, &mut rng), run(off, &mut rng));
    for l in BAND.0..BAND.1 {
        let mean = (0..ND).map(|d| held.get(l, d, d).re).sum::<f64>() / ND as f64;
        assert!(asked.get(l, ND - 1, ND - 1).re == 0.0);
        assert!(held.get(l, ND - 1, ND - 1).re > 0.005 * mean, "line {l}");
        let (is, was) = (power(&structure, &held, l), power(&structure, &asked, l));
        assert!(is <= was * (1.0 + 1e-6), "line {l}: {is} over {was}");
    }
}

#[test]
fn a_loop_of_another_size_is_refused() {
    let mut rng = Rng::new(7);
    let (identified, structure) = (random(&mut rng), random(&mut rng));
    let mut u = FrfUpdater::new(&identified, BAND, settings(4));
    let mut wrong = spectra(&structure, &mut rng, ND);
    wrong.drive = HermitianStack::zeros(LINES, ND + 1);
    let e = u.update(&wrong).unwrap_err();
    assert!(e.0.contains("do not match"), "{e}");
    assert_eq!(u.updates(), 0);
}

// -------------------------------------------------------------------------
// The correction of the laws that share the closed loop
// -------------------------------------------------------------------------

const CORRECTED: [BuiltinMimo; 5] = [
    BuiltinMimo::PseudoInverse,
    BuiltinMimo::ShapeConstrained,
    BuiltinMimo::BuzzMatched,
    BuiltinMimo::MinimumDrive,
    BuiltinMimo::NearlyIndependent,
];

/// A structure whose FRF is known, with no noise, and a reference (and an
/// identification) one source drives through every shaker: a drive the most
/// correlation changes on every line.
fn one_source(seed: u64) -> Synthetic {
    let mut s = Synthetic::random(seed, 6, 4, 24);
    s.eps = 0.0;
    let mut rng = Rng::new(seed + 100);
    let mut x = HermitianStack::zeros(24, 4);
    for l in s.setup.band.0..s.setup.band.1 {
        let v: Vec<C64> = (0..4).map(|_| rng.cnormal()).collect();
        for r in 0..4 {
            for c in r..4 {
                x.set(l, r, c, v[r] * v[c].conj());
            }
        }
    }
    s.setup.reference = congruence(&s.plant, &x);
    s.sysid_response = s.setup.reference.clone();
    s.sysid_drive = x;
    s
}

/// The drives of `loops` loops with the FRF updated, each played as the law gave
/// it, and the lines the two limits changed on the last. `without` is a loop whose
/// spectra hold a value that is not a number (`true`) or are not there (`false`).
fn updated_run(
    law: BuiltinMimo,
    s: &mut Synthetic,
    given: &[(&str, ParamVal)],
    loops: u64,
    without: Option<(u64, bool)>,
) -> (Vec<HermitianStack>, f64) {
    let mut l = law
        .build(&s.setup, &law.spec().resolve(given).expect("valid"))
        .expect("builds");
    let needs = l.needs().to_vec();
    let mut response = s.sysid_response.clone();
    let mut last = s.sysid_drive.clone();
    let (mut drives, mut raised) = (Vec::new(), 0.0);
    for k in 0..=loops {
        match without {
            Some((at, true)) if at == k => {
                let own = s.loop_spectra.as_mut().expect("a loop was measured");
                own.response.set(4, 0, 0, C64::new(f64::NAN, 0.0));
            }
            Some((at, false)) if at == k => s.loop_spectra = None,
            _ => {}
        }
        let csd = common::cross(&s.plant, &last);
        let inputs = s.inputs(&response, &last, &csd, k, &needs);
        let out = if k == 0 {
            l.seed(&inputs)
        } else {
            l.iterate(&inputs)
        }
        .unwrap_or_else(|e| panic!("{law:?} loop {k}: {e:?}"));
        raised = out
            .diagnostics
            .iter()
            .find_map(|d| match (d.key.as_str(), &d.data) {
                ("frf_raised_lines", DiagnosticData::Scalar(v)) => Some(*v),
                _ => None,
            })
            .expect("reported");
        last = out.drive.clone();
        drives.push(out.drive);
        response = s.respond(&last, k + 1);
        s.measure(&response.clone(), &last.clone());
    }
    (drives, raised)
}

/// The least drive and most correlation change the drive after the law gave it, and
/// the response then misses the reference though the FRF is exact. That miss is not
/// the FRF's, and correcting it raised the drive against the limits every loop.
#[test]
fn the_correction_does_not_work_against_the_least_drive_and_most_correlation() {
    for law in CORRECTED {
        let mut s = one_source(11);
        let (drives, raised) = updated_run(law, &mut s, &[], 40, None);
        assert!(raised > 0.0, "{law:?}: the limits changed no line");
        let (lo, hi) = s.setup.band;
        // The first update's drive is the first one held to the limits.
        let moved = (lo..hi)
            .map(|l| line_rel(&drives[1], &drives[40], l))
            .fold(0.0f64, f64::max);
        println!("{law:?}: {raised} lines changed, the drive moved {moved:.2e} over 39 loops");
        assert!(moved < 1e-6, "{law:?}: the drive moved {moved:e}");
    }
}

/// The part of the miss that is the FRF's is still corrected: with an estimate 3 dB
/// under the structure, hardly replaced yet, the response comes closer to the
/// reference than with next to no correction.
#[test]
fn the_correction_still_makes_up_for_an_frf_that_is_wrong() {
    for law in CORRECTED {
        let miss = |convergence: f64| {
            let mut s = one_source(12);
            s.frf = scaled(&s.plant, C64::new(10f64.powf(-3.0 / 20.0), 0.0));
            let given = [("convergence", ParamVal::Number(convergence))];
            let (drives, _) = updated_run(law, &mut s, &given, 3, None);
            let y = congruence(&s.plant, &drives[3]);
            let (lo, hi) = s.setup.band;
            let sum = |g: &HermitianStack| -> f64 { (lo..hi).flat_map(|l| g.diagonal(l)).sum() };
            10.0 * (sum(&y) / sum(&s.setup.reference)).log10()
        };
        let (with, without) = (miss(0.5), miss(0.1));
        println!("{law:?}: {with:+.2} dB corrected, {without:+.2} dB hardly corrected");
        assert!(without > 0.5, "{law:?}: {without}");
        assert!(
            with.abs() < 0.8 * without,
            "{law:?}: {with} against {without}"
        );
    }
}

/// A loop left out of the update leaves the FRF, and so the factor, as they were: the
/// correction does not read its spectra either, on any line.
#[test]
fn a_loop_left_out_of_the_update_is_left_out_of_the_correction() {
    for law in CORRECTED {
        let run = |spoiled: bool| {
            let mut s = one_source(13);
            s.frf = scaled(&s.plant, C64::new(10f64.powf(-3.0 / 20.0), 0.0));
            updated_run(law, &mut s, &[], 4, Some((4, spoiled))).0
        };
        let (spoiled, absent) = (run(true), run(false));
        assert!(
            spoiled[4] != spoiled[3],
            "{law:?}: loop 4 corrected nothing"
        );
        assert!(
            spoiled[4] == absent[4],
            "{law:?}: the spoiled loop was read"
        );
    }
}
