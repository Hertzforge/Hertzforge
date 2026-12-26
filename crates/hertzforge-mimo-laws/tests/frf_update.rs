//! The shared FRF update, against a structure whose FRF is known and an
//! identification that is wrong about it. Every loop here has fewer frames than
//! there are drives, so no loop could give an FRF by itself.

mod common;

use common::Rng;
use hertzforge_mimo_laws::{FrfUpdateSettings, FrfUpdater, WithFrfUpdate};
use hertzforge_sdm::law::{
    LawError, LoopSpectra, MimoControlLaw, MimoInput, MimoLoopInputs, MimoLoopOutputs, MimoShape,
    Tolerances,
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
