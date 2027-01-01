//! Unit tests for the control core: every [`HinvConfig`] knob, the three
//! [`CompositeMode`]s, the notch clamp arbitration, and the per-bin
//! divergence accounting. These are pure-math tests over synthetic
//! per-loop inputs; the closed-loop adversarial fixtures live in
//! `tests/adversarial.rs`.

use super::*;

/// A flat in-band target over `[lo,hi)` on an `n`-bin grid.
fn flat_target(n: usize, lo: usize, hi: usize, level: f64) -> Vec<f64> {
    let mut t = vec![0.0; n];
    for v in t.iter_mut().take(hi).skip(lo) {
        *v = level;
    }
    t
}

/// Build a `LoopInputs` from parts, with an empty notch mask by default.
struct Fixture {
    target: Vec<f64>,
    measured: Vec<f64>,
    h_mag2: Vec<f64>,
    coherence: Vec<f64>,
    notched: Vec<bool>,
    level_db: f64,
    df_hz: f64,
    band: (usize, usize),
}

impl Fixture {
    fn inputs(&self) -> LoopInputs<'_> {
        LoopInputs {
            target_psd: &self.target,
            measured_psd: &self.measured,
            h_mag2: &self.h_mag2,
            coherence: &self.coherence,
            current_level_db: self.level_db,
            df_hz: self.df_hz,
            notched_bins: &self.notched,
            band: self.band,
            // Not modeled here: the synthetic measurement has no estimator.
            dof: 0.0,
        }
    }
}

// ---------------------------------------------------------------------------
// composite modes
// ---------------------------------------------------------------------------

#[test]
fn composite_weighted_avg_is_the_weighted_mean() {
    let a = vec![1.0, 2.0, 3.0];
    let b = vec![3.0, 2.0, 1.0];
    // equal weights -> plain average.
    let c = composite_psd(
        &[a.clone(), b.clone()],
        &[1.0, 1.0],
        CompositeMode::WeightedAvg,
    )
    .unwrap();
    assert_eq!(c, vec![2.0, 2.0, 2.0]);
    // 3:1 weighting toward `a`.
    let c = composite_psd(&[a, b], &[3.0, 1.0], CompositeMode::WeightedAvg).unwrap();
    // bin 0: 0.75*1 + 0.25*3 = 1.5
    assert!((c[0] - 1.5).abs() < 1e-12);
    assert!((c[2] - 2.5).abs() < 1e-12);
}

#[test]
fn composite_min_max_with_equal_weights_equal_the_true_min_and_max() {
    // Two equally weighted controls: `max` is the louder channel and `min` the
    // quieter one, line by line, with no 1/N scaling.
    let a = vec![1.0, 4.0, 3.0];
    let b = vec![2.0, 2.0, 3.0];
    let cmax = composite_psd(&[a.clone(), b.clone()], &[1.0, 1.0], CompositeMode::Max).unwrap();
    assert_eq!(cmax, vec![2.0, 4.0, 3.0]);
    let cmin = composite_psd(&[a, b], &[1.0, 1.0], CompositeMode::Min).unwrap();
    assert_eq!(cmin, vec![1.0, 2.0, 3.0]);
    // Any common scale of the weights gives the same composite.
    let c3 = composite_psd(&[vec![5.0], vec![7.0]], &[0.25, 0.25], CompositeMode::Max).unwrap();
    assert_eq!(c3, vec![7.0]);
}

#[test]
fn composite_min_and_max_operate_on_weighted_psds() {
    let a = vec![1.0, 4.0];
    let b = vec![2.0, 2.0];
    // weights 1 and 2: relative to the largest weight, a is scaled by 0.5 and b
    // is unscaled. Weighted PSDs are a/2 and b.
    // min: bin0 min(0.5, 2.0)=0.5 ; bin1 min(2.0, 2.0)=2.0
    let cmin = composite_psd(&[a.clone(), b.clone()], &[1.0, 2.0], CompositeMode::Min).unwrap();
    assert!((cmin[0] - 0.5).abs() < 1e-12);
    assert!((cmin[1] - 2.0).abs() < 1e-12);
    // max: bin0 max(0.5, 2.0)=2.0 ; bin1 max(2.0, 2.0)=2.0
    let cmax = composite_psd(&[a, vec![1.0, 1.0]], &[1.0, 2.0], CompositeMode::Max).unwrap();
    assert!((cmax[0] - 1.0).abs() < 1e-12);
    assert!((cmax[1] - 2.0).abs() < 1e-12);
}

#[test]
fn composite_weighting_shifts_min_and_max_binding_channel() {
    // Heavily up-weight channel a: its weighted PSD dominates the max, and down-
    // weighting b makes b the binding min.
    let a = vec![1.0];
    let b = vec![1.0];
    let cmax = composite_psd(&[a.clone(), b.clone()], &[9.0, 1.0], CompositeMode::Max).unwrap();
    // weights relative to the largest are 1 and 1/9: max(1, 1/9)=1 -> a binds the max.
    assert!((cmax[0] - 1.0).abs() < 1e-12);
    let cmin = composite_psd(&[a, b], &[9.0, 1.0], CompositeMode::Min).unwrap();
    assert!((cmin[0] - 1.0 / 9.0).abs() < 1e-12); // b binds the min
}

#[test]
fn composite_rejects_bad_shapes_and_weights() {
    assert!(matches!(
        composite_psd(&[], &[], CompositeMode::WeightedAvg),
        Err(ControlError::BadComposite(_))
    ));
    assert!(matches!(
        composite_psd(&[vec![1.0]], &[1.0, 2.0], CompositeMode::WeightedAvg),
        Err(ControlError::BadComposite(_))
    ));
    assert!(matches!(
        composite_psd(
            &[vec![1.0, 2.0], vec![1.0]],
            &[1.0, 1.0],
            CompositeMode::WeightedAvg
        ),
        Err(ControlError::BadComposite(_))
    ));
    // zero-sum weights rejected (no silent zero composite).
    assert!(matches!(
        composite_psd(
            &[vec![1.0], vec![2.0]],
            &[0.0, 0.0],
            CompositeMode::WeightedAvg
        ),
        Err(ControlError::BadComposite(_))
    ));
}

// ---------------------------------------------------------------------------
// notch clamp behavior
// ---------------------------------------------------------------------------

#[test]
fn notch_clamps_drive_and_reports_mask() {
    let mut ns = NotchSet::unlimited(4);
    // explicit drive ceiling on two bins.
    ns.set_drive_ceiling(&[f64::INFINITY, 2.0, 0.5, f64::INFINITY])
        .unwrap();
    let mut drive = vec![1.0, 5.0, 1.0, 3.0];
    let rep = ns.apply(&mut drive);
    assert_eq!(drive, vec![1.0, 2.0, 0.5, 3.0]);
    assert_eq!(rep.notched_lines, vec![1, 2]);
    assert_eq!(rep.notched, vec![false, true, true, false]);
}

#[test]
fn notch_maps_response_ceiling_through_h() {
    // A response ceiling of 4 g^2/Hz at a bin with |H|^2 = 2 becomes a drive ceiling
    // of 4/2 = 2. A bin with |H|^2 below the floor is left unlimited (+inf).
    let mut ns = NotchSet::unlimited(3);
    ns.add_channel_ceiling(&[4.0, 4.0, 4.0], &[2.0, 1e-9, 8.0], 1e-6)
        .unwrap();
    let c = ns.ceiling();
    assert!((c[0] - 2.0).abs() < 1e-12);
    assert!(c[1].is_infinite(), "un-driveable bin must stay unlimited");
    assert!((c[2] - 0.5).abs() < 1e-12);
}

#[test]
fn notch_takes_tightest_ceiling_across_channels() {
    let mut ns = NotchSet::unlimited(2);
    ns.add_channel_ceiling(&[10.0, 10.0], &[1.0, 1.0], 1e-6)
        .unwrap();
    ns.add_channel_ceiling(&[3.0, 20.0], &[1.0, 1.0], 1e-6)
        .unwrap();
    let c = ns.ceiling();
    assert!((c[0] - 3.0).abs() < 1e-12); // second channel tighter at bin 0
    assert!((c[1] - 10.0).abs() < 1e-12); // first channel tighter at bin 1
}

#[test]
fn notch_rejects_grid_mismatch() {
    let mut ns = NotchSet::unlimited(2);
    assert!(matches!(
        ns.add_channel_ceiling(&[1.0], &[1.0], 0.0),
        Err(ControlError::BadInputs(_))
    ));
    assert!(matches!(
        ns.set_drive_ceiling(&[1.0, 2.0, 3.0]),
        Err(ControlError::BadInputs(_))
    ));
}

// ---------------------------------------------------------------------------
// HinvConfig knob validation
// ---------------------------------------------------------------------------

#[test]
fn config_default_validates() {
    assert!(HinvConfig::default().validate().is_ok());
}

#[test]
fn config_rejects_every_bad_knob() {
    let bad = [
        HinvConfig {
            lambda: Some(-1.0),
            ..Default::default()
        },
        HinvConfig {
            trust_coherence_floor: -0.1,
            ..Default::default()
        },
        HinvConfig {
            trust_coherence_floor: 1.1,
            ..Default::default()
        },
        HinvConfig {
            trust_h_floor_frac: 1.0,
            ..Default::default()
        },
        HinvConfig {
            max_correction_db_per_iter: 0.0,
            ..Default::default()
        },
        HinvConfig {
            svd_keep: Some(0),
            ..Default::default()
        },
        HinvConfig {
            divergence_n: 0,
            ..Default::default()
        },
        HinvConfig {
            servo_rate_db_per_s: 0.0,
            ..Default::default()
        },
        HinvConfig {
            servo_fault_fraction: 0.0,
            ..Default::default()
        },
        HinvConfig {
            servo_fault_fraction: 1.0,
            ..Default::default()
        },
        HinvConfig {
            servo_drive_ceiling: 0.0,
            ..Default::default()
        },
    ];
    for (i, cfg) in bad.iter().enumerate() {
        assert!(cfg.validate().is_err(), "bad config {i} accepted");
    }
}

#[test]
fn config_svd_keep_is_accepted_but_inert_for_siso() {
    // svd_keep >= 1 is accepted (MIMO-future); it changes no SISO behavior.
    let n = 16;
    let band = (2, 14);
    let target = flat_target(n, band.0, band.1, 1.0);
    let cfg_none = HinvConfig::default();
    let cfg_svd = HinvConfig {
        svd_keep: Some(3),
        ..Default::default()
    };
    let mut law_none = HinvLaw::new(cfg_none, &target, band, 1.0).unwrap();
    let mut law_svd = HinvLaw::new(cfg_svd, &target, band, 1.0).unwrap();

    let h_mag2 = vec![1.0; n];
    let coherence = vec![1.0; n];
    let fx = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2,
        coherence,
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    let out_none = law_none.init(&fx.inputs()).expect("valid inputs");
    let out_svd = law_svd.init(&fx.inputs()).expect("valid inputs");
    assert_eq!(
        out_none.drive_psd, out_svd.drive_psd,
        "svd_keep changed SISO seed drive"
    );
}

#[test]
fn law_new_rejects_bad_band_and_empty_target() {
    let target = flat_target(8, 2, 6, 1.0);
    assert!(HinvLaw::new(HinvConfig::default(), &target, (6, 2), 1.0).is_err());
    assert!(HinvLaw::new(HinvConfig::default(), &target, (0, 20), 1.0).is_err());
    // no in-band energy.
    let empty = vec![0.0; 8];
    assert!(HinvLaw::new(HinvConfig::default(), &empty, (2, 6), 1.0).is_err());
}

// ---------------------------------------------------------------------------
// seed + trust gate + clamp + divergence
// ---------------------------------------------------------------------------

#[test]
fn init_seed_matches_target_over_flat_unit_plant() {
    // With |H|^2 = 1 everywhere and a flat target, the seed drive shape equals the
    // target (drive = target / |H|^2), and the drive at unit level equals the target.
    let n = 32;
    let band = (4, 28);
    let target = flat_target(n, band.0, band.1, 0.01);
    let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 2.0).unwrap();
    let fx = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: vec![1.0; n],
        coherence: vec![1.0; n],
        notched: vec![],
        level_db: 0.0,
        df_hz: 2.0,
        band,
    };
    let out = law.init(&fx.inputs()).expect("valid inputs");
    // In-band bins equal the target: every line is at the peak gain, far above the
    // trust gain floor, so the seed is the exact inverse.
    for (k, (&d, &t)) in out
        .drive_psd
        .iter()
        .zip(target.iter())
        .enumerate()
        .take(band.1)
        .skip(band.0)
    {
        assert!(
            (d - t).abs() < 1e-12 * t.max(1e-9),
            "bin {k}: seed drive {d} != target {t}"
        );
    }
    // Out-of-band stays zero.
    assert_eq!(out.drive_psd[0], 0.0);
    assert_eq!(out.drive_psd[n - 1], 0.0);
}

/// A plant that rolls off toward the low end of the band, as an electrodynamic
/// shaker's acceleration gain does: a line at 0.03 of the in-band peak (under
/// the 0.05 trust gain floor), then lines at 0.08, 0.15 and 0.2, and the peak
/// gain 1 over the rest.
fn low_end_rolloff_fixture() -> (Fixture, Vec<f64>) {
    let n = 40;
    let band = (4, 36);
    let target = flat_target(n, band.0, band.1, 0.01);
    let mut h = vec![1.0f64; n];
    for (k, v) in h.iter_mut().enumerate().take(band.1).skip(band.0) {
        *v = match k {
            4 => 0.03,
            5..=6 => 0.08,
            7..=8 => 0.15,
            9..=12 => 0.2,
            _ => 1.0,
        };
    }
    let h_mag2: Vec<f64> = h.iter().map(|&x| x * x).collect();
    let fx = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2,
        coherence: vec![1.0; n],
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    (fx, target)
}

#[test]
fn seed_is_the_exact_inverse_on_lines_above_the_trust_gain_floor() {
    // Lines at 0.08, 0.15 and 0.2 of the peak gain are above a 0.05 trust
    // floor, so the seed is target/|H|^2 there. A (0.05*Hmax)^2 Tikhonov seed
    // is short by (1 + eps/|H|^2)^2: -2.9 dB at 0.08, -0.9 dB at 0.15, -0.5 dB
    // at 0.2.
    let (fx, target) = low_end_rolloff_fixture();
    let cfg = HinvConfig {
        trust_h_floor_frac: 0.05,
        ..Default::default()
    };
    let mut law = HinvLaw::new(cfg, &target, fx.band, 1.0).unwrap();
    let out = law.init(&fx.inputs()).expect("valid inputs");
    let mut worst = 0.0f64;
    for k in 5..=12 {
        let want = target[k] / fx.h_mag2[k];
        let err_db = 10.0 * (out.drive_psd[k] / want).log10();
        eprintln!(
            "line {k}: |H| {:.2} seed {err_db:+.3} dB",
            fx.h_mag2[k].sqrt()
        );
        worst = worst.max(err_db.abs());
    }
    assert!(worst < 0.1, "seed off target/|H|^2 by {worst:.3} dB");
    // The peak-gain lines are exact as well.
    for k in 13..36 {
        let err_db = 10.0 * (out.drive_psd[k] / target[k]).log10();
        assert!(err_db.abs() < 0.1, "line {k}: {err_db:+.3} dB");
    }
}

#[test]
fn seed_is_the_exact_inverse_on_every_line_with_the_default_gate() {
    // The gain floor is off by default: the line at 0.03 of the peak, which a
    // 0.05 floor seeds 4.4 dB short, is seeded at target/|H|^2 like the rest.
    let (fx, target) = low_end_rolloff_fixture();
    let cfg = HinvConfig::default();
    assert_eq!(
        cfg.trust_h_floor_frac, 0.0,
        "the gain floor is off by default"
    );
    let mut law = HinvLaw::new(cfg, &target, fx.band, 1.0).unwrap();
    let out = law.init(&fx.inputs()).expect("valid inputs");
    for k in fx.band.0..fx.band.1 {
        let err_db = 10.0 * (out.drive_psd[k] * fx.h_mag2[k] / target[k]).log10();
        assert!(
            err_db.abs() < 1e-9,
            "line {k}: |H| {:.2}, seed {err_db:+.3} dB off target/|H|^2",
            fx.h_mag2[k].sqrt()
        );
    }
}

#[test]
fn a_line_with_no_usable_gain_gets_no_drive_and_is_held() {
    // With the floor off, nothing bounds the inverse but the gain itself: a line
    // whose |H|^2 is 0, NaN or infinite gets no drive, and so does one whose
    // inverse overflows. None of them reaches the drive as a non-finite value,
    // and the gate holds the three with no usable gain.
    let (mut fx, target) = low_end_rolloff_fixture();
    fx.h_mag2[4] = 0.0;
    fx.h_mag2[5] = f64::NAN;
    fx.h_mag2[6] = f64::INFINITY;
    fx.h_mag2[7] = 1e-320;
    let mut law = HinvLaw::new(HinvConfig::default(), &target, fx.band, 1.0).unwrap();
    let out = law.init(&fx.inputs()).expect("valid inputs");
    for k in 4..=7 {
        assert_eq!(out.drive_psd[k], 0.0, "line {k} (|H|^2 {})", fx.h_mag2[k]);
    }
    assert!(out.drive_psd.iter().all(|d| d.is_finite()));
    let out = law.iterate(&fx.inputs()).expect("valid inputs");
    for k in [4, 5, 6] {
        assert!(
            out.diagnostics.untrusted_bins.contains(&k),
            "line {k} (|H|^2 {}) is not held",
            fx.h_mag2[k]
        );
    }
    assert!(out.drive_psd.iter().all(|d| d.is_finite()));
}

#[test]
fn seed_holds_a_line_under_the_trust_gain_floor_at_the_floor() {
    // With a 0.05 floor set, a line at 0.03 of the peak is under it: its seed is
    // target over the floor's |H|^2, (0.05 * 1)^2, not target/0.03^2.
    let (fx, target) = low_end_rolloff_fixture();
    let cfg = HinvConfig {
        trust_h_floor_frac: 0.05,
        ..Default::default()
    };
    let floor2 = (cfg.trust_h_floor_frac * 1.0f64).powi(2);
    let mut law = HinvLaw::new(cfg, &target, fx.band, 1.0).unwrap();
    let out = law.init(&fx.inputs()).expect("valid inputs");
    let d = out.drive_psd[4];
    let want = target[4] / floor2;
    let err_db = 10.0 * (d / want).log10();
    eprintln!("gated line: seed {d:.4e}, target/floor {want:.4e}, {err_db:+.3} dB");
    assert!(d.is_finite() && d > 0.0, "gated seed {d}");
    assert!(
        err_db.abs() < 0.01,
        "gated seed off target/floor by {err_db:+.3} dB"
    );
    // And a line with no measured gain at all gets no drive.
    let mut fx0 = fx;
    fx0.h_mag2[4] = 0.0;
    let cfg0 = HinvConfig {
        trust_h_floor_frac: 0.05,
        ..Default::default()
    };
    let mut law0 = HinvLaw::new(cfg0, &target, fx0.band, 1.0).unwrap();
    let out0 = law0.init(&fx0.inputs()).expect("valid inputs");
    assert_eq!(out0.drive_psd[4], 0.0);
}

#[test]
fn an_explicit_lambda_is_still_tikhonov() {
    // The operator's lambda keeps its meaning: |Hinv|^2 = |H|^2/(|H|^2+lambda)^2.
    let (fx, target) = low_end_rolloff_fixture();
    let lambda = 1e-2;
    let cfg = HinvConfig {
        lambda: Some(lambda),
        ..Default::default()
    };
    let mut law = HinvLaw::new(cfg, &target, fx.band, 1.0).unwrap();
    let out = law.init(&fx.inputs()).expect("valid inputs");
    for k in fx.band.0..fx.band.1 {
        let h2 = fx.h_mag2[k];
        let want = target[k] * h2 / (h2 + lambda).powi(2);
        assert!(
            (out.drive_psd[k] - want).abs() <= 1e-12 * want,
            "line {k}: {} vs {want}",
            out.drive_psd[k]
        );
    }
}

/// One trim of a 16-line band with a low-coherence line (5, coherence 0.2), a
/// coherent low-gain line (9, `|H|` 0.001 of the peak) and line 3 4x high,
/// under `cfg`. Returns the lines held and the shape before and after.
fn trim_with_a_low_coherence_and_a_low_gain_line(
    cfg: HinvConfig,
) -> (Vec<usize>, Vec<f64>, Vec<f64>) {
    let n = 20;
    let band = (2, 18);
    let target = flat_target(n, band.0, band.1, 1.0);
    let mut law = HinvLaw::new(cfg, &target, band, 1.0).unwrap();

    let mut h_mag2 = vec![1.0; n];
    let mut coherence = vec![1.0; n];
    // Bin 5: low coherence (below 0.5 default floor).
    coherence[5] = 0.2;
    // Bin 9: low |H| (0.001 of the peak), fully coherent.
    h_mag2[9] = 1e-6;
    let fx0 = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: h_mag2.clone(),
        coherence: coherence.clone(),
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.init(&fx0.inputs()).expect("valid inputs");
    let shape_before = law.shape().to_vec();

    // Measure a NON-UNIFORM error (bin 3 is 4x high, bins 5 and 9 4x low, the
    // others on target). A uniform error is a level error the servo owns and
    // the mean-preserving renorm cancels; a differential error is a SHAPE error
    // the trim must correct at every trusted bin.
    let mut measured = target.clone();
    measured[3] = target[3] * 4.0;
    measured[5] = target[5] * 0.25;
    measured[9] = target[9] * 0.25;
    let fx = Fixture {
        target,
        measured,
        h_mag2,
        coherence,
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    let out = law.iterate(&fx.inputs()).expect("valid inputs");
    (
        out.diagnostics.untrusted_bins,
        shape_before,
        law.shape().to_vec(),
    )
}

#[test]
fn trust_gate_holds_low_coherence_bins_and_corrects_coherent_low_gain_bins() {
    let (held, before, after) =
        trim_with_a_low_coherence_and_a_low_gain_line(HinvConfig::default());
    assert_eq!(
        held,
        vec![5],
        "the default gate holds the low-coherence line only"
    );
    assert!((after[5] - before[5]).abs() < 1e-12, "held bin 5 moved");
    // The trim is a shape: bin 9 against an on-target trusted bin. (Bin 9's
    // seed carries most of the shape's sum, so the mean-preserving renorm
    // moves the other lines down rather than bin 9 up; the servo owns level.)
    let up_db = 10.0 * ((after[9] / after[10]) / (before[9] / before[10])).log10();
    eprintln!("coherent low-gain bin 9: trimmed {up_db:+.3} dB against bin 10");
    assert!(
        up_db > 1.0,
        "coherent low-gain bin 9 was not raised: {up_db:+.3} dB"
    );
    assert!(
        (after[3] - before[3]).abs() > 1e-9,
        "trusted bin 3 did not move"
    );
}

#[test]
fn an_operator_gain_floor_still_holds_low_gain_bins() {
    let cfg = HinvConfig {
        trust_h_floor_frac: 0.05,
        ..Default::default()
    };
    let (held, before, after) = trim_with_a_low_coherence_and_a_low_gain_line(cfg);
    assert_eq!(held, vec![5, 9]);
    for k in [5, 9] {
        assert!((after[k] - before[k]).abs() < 1e-12, "held bin {k} moved");
    }
    assert!(
        (after[3] - before[3]).abs() > 1e-9,
        "trusted bin 3 did not move"
    );
}

#[test]
fn correction_clamp_bounds_the_per_iter_step() {
    // A huge single-bin error must clamp the trim step at max_correction_db_per_iter.
    let n = 12;
    let band = (2, 10);
    let target = flat_target(n, band.0, band.1, 1.0);
    let cfg = HinvConfig {
        max_correction_db_per_iter: 2.0,
        ..Default::default()
    };
    let mut law = HinvLaw::new(cfg, &target, band, 1.0).unwrap();
    let fx0 = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: vec![1.0; n],
        coherence: vec![1.0; n],
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.init(&fx0.inputs()).expect("valid inputs");
    let shape_before = law.shape().to_vec();

    // Measured is 100x LOW at bin 4 (target/meas = 100 => would want +20 dB); clamp
    // to +2 dB => step ratio 10^(2/10) ~= 1.585.
    let mut measured = target.clone();
    measured[4] = target[4] / 100.0;
    let fx = Fixture {
        target,
        measured,
        h_mag2: vec![1.0; n],
        coherence: vec![1.0; n],
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    let out = law.iterate(&fx.inputs()).expect("valid inputs");
    assert!(out.diagnostics.clamped_bins.contains(&4));
    // The pre-renormalization step was clamped to 10^(0.2) ~= 1.585. Renormalization
    // scales the whole set slightly, but the bin-4 growth is bounded well under 100x.
    let grew = law.shape()[4] / shape_before[4].max(1e-30);
    assert!(grew < 2.0, "bin 4 grew {grew}x, exceeds the clamp bound");
    assert!(grew > 1.0, "bin 4 did not grow at all");
}

#[test]
fn divergence_reported_after_n_consecutive_clamped_iters() {
    // Hold a persistent, un-satisfiable error at one bin so it clamps every loop;
    // after divergence_n consecutive clamps the bin is reported divergent.
    let n = 10;
    let band = (2, 8);
    let target = flat_target(n, band.0, band.1, 1.0);
    let cfg = HinvConfig {
        max_correction_db_per_iter: 1.0,
        divergence_n: 4,
        ..Default::default()
    };
    let mut law = HinvLaw::new(cfg, &target, band, 1.0).unwrap();
    let h_mag2 = vec![1.0; n];
    let coherence = vec![1.0; n];
    let fx0 = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: h_mag2.clone(),
        coherence: coherence.clone(),
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.init(&fx0.inputs()).expect("valid inputs");

    // Persistently report bin 4 as far below target every loop -> clamps every loop.
    let mut measured = target.clone();
    measured[4] = target[4] / 1000.0;
    let mut divergent_at = None;
    for loop_i in 1..=6u32 {
        let fx = Fixture {
            target: target.clone(),
            measured: measured.clone(),
            h_mag2: h_mag2.clone(),
            coherence: coherence.clone(),
            notched: vec![],
            level_db: 0.0,
            df_hz: 1.0,
            band,
        };
        let out = law.iterate(&fx.inputs()).expect("valid inputs");
        assert!(out.diagnostics.clamped_bins.contains(&4));
        if out.diagnostics.divergent_bins.contains(&4) && divergent_at.is_none() {
            divergent_at = Some(loop_i);
        }
    }
    assert_eq!(
        divergent_at,
        Some(4),
        "bin 4 should be flagged divergent at the 4th consecutive clamp"
    );
}

#[test]
fn a_non_clamping_iter_resets_the_divergence_streak() {
    let n = 10;
    let band = (2, 8);
    let target = flat_target(n, band.0, band.1, 1.0);
    let cfg = HinvConfig {
        max_correction_db_per_iter: 1.0,
        divergence_n: 3,
        ..Default::default()
    };
    let mut law = HinvLaw::new(cfg, &target, band, 1.0).unwrap();
    let h_mag2 = vec![1.0; n];
    let coherence = vec![1.0; n];
    let base = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: h_mag2.clone(),
        coherence: coherence.clone(),
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.init(&base.inputs()).expect("valid inputs");

    let mut clamped = target.clone();
    clamped[4] = target[4] / 1000.0;
    // Two clamped loops (streak 2), then one on-target loop (reset), then two more.
    let seq = [true, true, false, true, true];
    let mut ever_divergent = false;
    for &clamp in &seq {
        let measured = if clamp {
            clamped.clone()
        } else {
            target.clone()
        };
        let fx = Fixture {
            target: target.clone(),
            measured,
            h_mag2: h_mag2.clone(),
            coherence: coherence.clone(),
            notched: vec![],
            level_db: 0.0,
            df_hz: 1.0,
            band,
        };
        let out = law.iterate(&fx.inputs()).expect("valid inputs");
        if out.diagnostics.divergent_bins.contains(&4) {
            ever_divergent = true;
        }
    }
    // Max consecutive clamps is 2 (< divergence_n 3), so never divergent.
    assert!(
        !ever_divergent,
        "streak did not reset on the on-target loop"
    );
}

#[test]
fn notched_bins_are_excluded_from_renormalization() {
    // A notched bin must not be re-inflated by the mean-preserving renorm, and it
    // must not count in the renorm set. Feed a notch mask and verify the notched
    // bin's shape is held while trusted bins renormalize among themselves.
    let n = 12;
    let band = (2, 10);
    let target = flat_target(n, band.0, band.1, 1.0);
    let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
    let h_mag2 = vec![1.0; n];
    let coherence = vec![1.0; n];
    let fx0 = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: h_mag2.clone(),
        coherence: coherence.clone(),
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.init(&fx0.inputs()).expect("valid inputs");
    let shape_before = law.shape().to_vec();

    // Notch bin 5; measure a uniform error so trusted bins want to move.
    let mut notched = vec![false; n];
    notched[5] = true;
    let measured: Vec<f64> = target.iter().map(|&t| t * 2.0).collect();
    let fx = Fixture {
        target,
        measured,
        h_mag2,
        coherence,
        notched,
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.iterate(&fx.inputs()).expect("valid inputs");
    // Notched bin held exactly.
    assert!(
        (law.shape()[5] - shape_before[5]).abs() < 1e-12,
        "notched bin 5 was modified by the trim/renorm"
    );
}

/// The drive's level after `loops` loops at `level_db`, lines 2 to 7 held down by a limit to a
/// tenth of their target and the rest read `rest` times theirs.
fn level_under_a_limit(level_db: f64, rest: f64, held: std::ops::Range<usize>) -> (f64, bool) {
    let (n, band) = (12, (2, 10));
    let target = flat_target(n, band.0, band.1, 1.0);
    let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
    let scale = 10f64.powf(level_db / 20.0);
    let mut fx = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: vec![1.0; n],
        coherence: vec![1.0; n],
        notched: vec![],
        level_db,
        df_hz: 1.0,
        band,
    };
    law.init(&fx.inputs()).expect("valid inputs");
    law.retarget_level(LevelCommand {
        level_db,
        target_rms: 8f64.sqrt() * scale,
    })
    .expect("retargets");
    fx.notched = (0..n).map(|k| held.contains(&k)).collect();
    fx.measured = (0..n)
        .map(|k| target[k] * scale * scale * if held.contains(&k) { 0.1 } else { rest })
        .collect();
    let mut out = None;
    for _ in 0..10 {
        out = Some(law.iterate(&fx.inputs()).expect("valid inputs"));
    }
    let out = out.unwrap();
    (out.level_cmd_db - level_db, out.diagnostics.servo_faulted)
}

/// With six of eight lines held down the level stays where the other two are on target, at any
/// level; it still comes down when those two read high; and a gauge that dies meanwhile is a
/// fault and not a reason to drive harder.
#[test]
fn a_limit_does_not_raise_the_level_of_the_lines_it_leaves() {
    for level_db in [0.0, -12.0] {
        let (moved, faulted) = level_under_a_limit(level_db, 1.0, 2..8);
        assert!(moved.abs() < 1e-9 && !faulted, "{level_db}: {moved} dB");
        let (moved, _) = level_under_a_limit(level_db, 1.5, 2..8);
        assert!(moved < -1.0, "{level_db}: {moved} dB");
        let (moved, faulted) = level_under_a_limit(level_db, 0.0, 2..8);
        assert!(moved.abs() < 1e-9 && faulted, "{level_db}: {moved} dB");
        let (moved, _) = level_under_a_limit(level_db, 1.0, 2..10);
        assert!(moved.abs() < 1e-9, "every line held: {moved} dB");
    }
}

#[test]
fn servo_fault_hold_on_dead_measurement() {
    // A measured RMS far below target (dead control channel) must latch the servo
    // fault and NOT ramp the level up.
    let n = 12;
    let band = (2, 10);
    let target = flat_target(n, band.0, band.1, 1.0);
    let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
    let h_mag2 = vec![1.0; n];
    let coherence = vec![1.0; n];
    let fx0 = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2: h_mag2.clone(),
        coherence: coherence.clone(),
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    let seed = law.init(&fx0.inputs()).expect("valid inputs");
    let level_before = seed.level_cmd_db;

    // Measured PSD is essentially zero (dead channel): RMS << target*fault_fraction.
    let measured = vec![1e-20; n];
    let fx = Fixture {
        target,
        measured,
        h_mag2,
        coherence,
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    let out = law.iterate(&fx.inputs()).expect("valid inputs");
    assert!(
        out.diagnostics.servo_faulted,
        "dead measurement did not latch fault"
    );
    assert!(
        (out.level_cmd_db - level_before).abs() < 1e-9,
        "servo ramped the level on a dead measurement (before {level_before}, after {})",
        out.level_cmd_db
    );
}

#[test]
fn law_reports_ragged_inputs_instead_of_panicking() {
    // A ragged grid must be absorbed (no panic in library paths): the law reports
    // it as a typed fault instead of indexing out of bounds, and its own state is
    // left untouched so the core can hold the drive already in force.
    let n = 8;
    let band = (2, 6);
    let target = flat_target(n, band.0, band.1, 1.0);
    let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
    let short = vec![0.0; 3];
    let inputs = LoopInputs {
        target_psd: &target,
        measured_psd: &short, // ragged
        h_mag2: &short,
        coherence: &short,
        current_level_db: 0.0,
        df_hz: 1.0,
        notched_bins: &[],
        band,
        dof: 0.0,
    };
    assert!(matches!(law.init(&inputs), Err(LawFault::BadInputs(_))));
    assert!(matches!(law.iterate(&inputs), Err(LawFault::BadInputs(_))));
    assert_eq!(law.drive_psd().len(), n, "the law's own drive is intact");
}

#[test]
fn retarget_moves_the_drive_by_exactly_the_commanded_scale() {
    // A commanded level change, straight after the seed, scales the whole drive by
    // the commanded power ratio: the servo starts AT the new level (its feedforward),
    // so nothing but the command moves the drive. The run core's change cap rebases
    // on exactly this, so a commanded step is never clamped.
    let n = 16;
    let band = (2, 12);
    let target = flat_target(n, band.0, band.1, 1.0);
    let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
    let fx = Fixture {
        target: target.clone(),
        measured: vec![0.0; n],
        h_mag2: vec![2.0; n],
        coherence: vec![1.0; n],
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    let seed = law.init(&fx.inputs()).expect("valid inputs");
    let cmd = LevelCommand {
        level_db: -12.0,
        target_rms: law.target_inband_rms() * 10f64.powf(-12.0 / 20.0),
    };
    let out = law.retarget_level(cmd).expect("retarget");
    let ratio = 10f64.powf(-12.0 / 10.0);
    for k in band.0..band.1 {
        let want = seed.drive_psd[k] * ratio;
        assert!(
            (out.drive_psd[k] - want).abs() <= 1e-12 * want.max(1e-300),
            "bin {k}: {} vs {want}",
            out.drive_psd[k]
        );
    }
    assert!((out.level_cmd_db + 12.0).abs() < 1e-9);
}

/// A level change keeps what the servo took off the drive, up to 6 dB of it, and never what
/// it added: a drive held at a ceiling winds the servo up.
#[test]
fn a_level_change_carries_the_trim_down_and_never_the_trim_up() {
    let n = 16;
    let band = (2, 12);
    let target = flat_target(n, band.0, band.1, 1.0);
    // The response's power over the reference at every loop, and the drive after a 6 dB
    // step down relative to the identification's own.
    let after = |over: f64, loops: usize| {
        let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
        let mut fx = Fixture {
            target: target.clone(),
            measured: vec![0.0; n],
            h_mag2: vec![1.0; n],
            coherence: vec![1.0; n],
            notched: vec![],
            level_db: 0.0,
            df_hz: 1.0,
            band,
        };
        let seed = law.init(&fx.inputs()).expect("valid inputs").drive_psd[5];
        fx.measured = target.iter().map(|t| t * over).collect();
        let mut before = 0.0;
        for _ in 0..loops {
            before = law
                .iterate(&fx.inputs())
                .expect("valid inputs")
                .level_cmd_db;
        }
        let out = law
            .retarget_level(LevelCommand {
                level_db: -6.0,
                target_rms: law.target_inband_rms() * 10f64.powf(-6.0 / 20.0),
            })
            .expect("retarget");
        (before, 10.0 * (out.drive_psd[5] / seed).log10())
    };
    let (before, drive) = after(1.3, 5);
    assert!(before < -1.0, "the servo took {before:.2} dB");
    assert!((drive - (before - 6.0)).abs() < 1e-6, "{drive:.2} dB");
    let (before, drive) = after(1.0 / 1.3, 5);
    assert!(before > 1.0, "the servo added {before:.2} dB");
    assert!((drive + 6.0).abs() < 1e-6, "{drive:.2} dB");
    let (before, drive) = after(4.0, 20);
    assert!(before < -10.0, "the servo took {before:.2} dB");
    assert!((drive + 6.0 + 6.0206).abs() < 1e-3, "{drive:.2} dB");
}

/// How far the shape trim moves the level. It keeps the mean drive, not the mean response, so
/// on an article with deep low-gain lines the level moves while the shape is corrected; the
/// servo takes it out. A resonance and an antiresonance 2 % off the identification, which is
/// lines 4 to 8 dB out, move the level by a quarter of a dB for a few loops and leave nothing.
#[test]
fn the_shape_trim_moves_the_level_by_a_quarter_of_a_db_at_most() {
    let (n, band) = (400, (10, 390));
    let target = flat_target(n, band.0, band.1, 0.01);
    let gain = |zero: f64, pole: f64| -> Vec<f64> {
        let part = |r: f64, q: f64| (1.0 - r * r).powi(2) + (r / q).powi(2);
        (0..n)
            .map(|k| part(k as f64 / zero, 50.0) / part(k as f64 / pole, 25.0))
            .collect()
    };
    let identified = gain(250.0, 120.0);
    for (zero, pole) in [(1.02, 1.0), (1.0, 1.02), (1.01, 1.01), (0.98, 1.0)] {
        let now = gain(250.0 * zero, 120.0 * pole);
        let mut law = HinvLaw::new(HinvConfig::default(), &target, band, 1.0).unwrap();
        let mut fx = Fixture {
            target: target.clone(),
            measured: vec![0.0; n],
            h_mag2: identified.clone(),
            coherence: vec![1.0; n],
            notched: vec![],
            level_db: 0.0,
            df_hz: 1.0,
            band,
        };
        let mut drive = law.init(&fx.inputs()).expect("valid inputs").drive_psd;
        let mut level = Vec::new();
        for _ in 0..30 {
            fx.measured = drive.iter().zip(&now).map(|(d, h)| d * h).collect();
            let power: f64 = fx.measured[band.0..band.1].iter().sum();
            level.push(10.0 * (power / (0.01 * (band.1 - band.0) as f64)).log10());
            drive = law.iterate(&fx.inputs()).expect("valid inputs").drive_psd;
        }
        // The trim's own: how far the level goes past where the change of gain put it.
        let start = level[0].abs();
        let most = level.iter().fold(0.0f64, |a, x| a.max(x.abs()));
        assert!(
            most - start < 0.25,
            "{zero} {pole}: {start:.2} to {most:.2} dB"
        );
        assert!(
            level[29].abs() < 0.02,
            "{zero} {pole}: {:+.3} dB",
            level[29]
        );
    }
}

#[test]
fn name_is_stable() {
    let target = flat_target(8, 2, 6, 1.0);
    let law = HinvLaw::new(HinvConfig::default(), &target, (2, 6), 1.0).unwrap();
    assert_eq!(law.name(), "hinv");
}

#[test]
fn config_round_trips_through_json() {
    let cfg = HinvConfig {
        lambda: Some(1e-4),
        svd_keep: Some(2),
        divergence_n: 7,
        ..Default::default()
    };
    let js = serde_json::to_string(&cfg).unwrap();
    let back: HinvConfig = serde_json::from_str(&js).unwrap();
    assert_eq!(cfg, back);
}

#[test]
fn a_config_saved_with_the_retired_suggest_beta_still_loads() {
    // Configs and reports written before the seed took its floor from the trust
    // gate carry `suggest_beta`; it is ignored, not refused.
    let mut v = serde_json::to_value(HinvConfig::default()).unwrap();
    v.as_object_mut()
        .unwrap()
        .insert("suggest_beta".into(), serde_json::json!(0.05));
    let back: HinvConfig = serde_json::from_value(v).unwrap();
    assert_eq!(back, HinvConfig::default());
}

#[test]
fn every_operator_knob_reads_and_sets_its_own_field() {
    let d = HinvConfig::default();
    assert!(d.validate().is_ok());
    for k in HinvConfig::KNOBS {
        let v = d
            .knob(k.key)
            .unwrap_or_else(|| panic!("{} is declared but cannot be read", k.key));
        assert!(
            v >= k.min && v <= k.max,
            "{}: default {v} outside [{}, {}]",
            k.key,
            k.min,
            k.max
        );
        // Set each knob to a value of its own and read the same value back,
        // with every other knob unchanged.
        let want = if k.kind == KnobKind::Integer {
            (k.min + 1.0).min(k.max)
        } else {
            k.min + 0.5 * (k.max - k.min).min(1.0)
        };
        let mut c = HinvConfig::default();
        c.set_knob(k.key, want)
            .unwrap_or_else(|e| panic!("{}: {e}", k.key));
        assert_eq!(c.knob(k.key), Some(want), "{}", k.key);
        for other in HinvConfig::KNOBS.iter().filter(|o| o.key != k.key) {
            assert_eq!(
                c.knob(other.key),
                d.knob(other.key),
                "{} moved {}",
                k.key,
                other.key
            );
        }
    }
    assert_eq!(d.knob("servo_rate_db_per_s"), None, "not a knob");
}

#[test]
fn a_knob_refuses_what_is_outside_its_declaration() {
    let mut c = HinvConfig::default();
    for (key, v) in [
        ("damping", 10.5),
        ("damping", -1.0),
        ("damping", f64::NAN),
        ("trust_h_floor_frac", 1.0),
        ("max_correction_db_per_iter", 0.0),
        ("divergence_n", 2.5),
        ("divergence_n", 0.0),
        ("servo_rate_db_per_s", 0.5),
    ] {
        assert!(c.set_knob(key, v).is_err(), "{key} = {v} was accepted");
    }
    assert_eq!(c, HinvConfig::default(), "a refused value changes nothing");
    c.set_knob("lambda", 0.0).unwrap();
    assert_eq!(c.lambda, None, "0 is the floored exact inverse");
    c.set_knob("lambda", 2.5e-3).unwrap();
    assert_eq!(c.lambda, Some(2.5e-3));
    c.set_knob("divergence_n", 12.0).unwrap();
    assert_eq!(c.divergence_n, 12);
}

/// A held line handed a new gain once it is trusted moves to the inverse of
/// that gain at the clamp rate; a held line whose coherence recovers with its
/// gain unchanged is trimmed as before, not seeded again.
#[test]
fn a_released_line_with_a_new_gain_moves_to_its_inverse_at_the_clamp_rate() {
    let n = 20;
    let band = (2, 18);
    let target = flat_target(n, band.0, band.1, 1.0);
    let cfg = HinvConfig::default();
    let clamp_db = cfg.max_correction_db_per_iter;
    let mut law = HinvLaw::new(cfg, &target, band, 1.0).unwrap();
    // Lines 4 and 6 identify at coherence 0.1; line 4's gain read 8 dB high
    // (so its seed is 8 dB low), line 6's is right.
    let mut h_mag2 = vec![1.0; n];
    let mut coherence = vec![1.0; n];
    coherence[4] = 0.1;
    coherence[6] = 0.1;
    h_mag2[4] = 10f64.powf(0.8);
    let mut fx = Fixture {
        target: target.clone(),
        measured: target.clone(),
        h_mag2,
        coherence,
        notched: vec![],
        level_db: 0.0,
        df_hz: 1.0,
        band,
    };
    law.init(&fx.inputs()).expect("seed");
    let seed4 = law.shape()[4];
    assert!((10.0 * seed4.log10() + 8.0).abs() < 1e-9, "seed {seed4}");
    // Held: the plant's true gain is 1, so line 4 measures 8 dB low.
    fx.measured[4] = seed4;
    let out = law.iterate(&fx.inputs()).expect("held loop");
    assert_eq!(out.diagnostics.untrusted_bins, vec![4, 6]);
    assert_eq!(law.shape()[4], seed4, "a held line moved");

    // Released: coherent, line 4 with its true gain, line 6 with its own.
    fx.coherence[4] = 0.9;
    fx.coherence[6] = 0.9;
    fx.h_mag2[4] = 1.0;
    let mut steps = Vec::new();
    for _ in 0..6 {
        let before = law.shape().to_vec();
        // The measurement follows the drive on a unit plant.
        fx.measured = law.drive_psd();
        let out = law.iterate(&fx.inputs()).expect("loop");
        assert!(out.diagnostics.untrusted_bins.is_empty());
        let after = law.shape();
        steps.push(10.0 * (after[4] / before[4]).log10());
        // Line 6 (gain unchanged, on target) is trimmed, not seeded again.
        assert!((10.0 * (after[6] / before[6]).log10()).abs() < 0.2);
    }
    eprintln!("released line 4 steps (dB) {steps:+.2?}");
    // At most the clamp a loop (the renorm adds a hair), the first ones at it.
    assert!(steps.iter().all(|s| *s <= clamp_db + 0.05), "{steps:?}");
    assert!(
        steps[0] > clamp_db - 0.1 && steps[1] > clamp_db - 0.1,
        "{steps:?}"
    );
    let end_db = 10.0 * law.shape()[4].log10();
    assert!(
        end_db.abs() < 0.3,
        "line 4 ends {end_db:+.2} dB off its inverse"
    );
}
