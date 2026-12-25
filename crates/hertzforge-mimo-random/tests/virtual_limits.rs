//! Virtual limits: a ceiling on a linear combination of the control channels, held by
//! the limit channels' mechanism (predicted scaling of the line's drive, then a
//! measured abort).
//!
//! The rigid plate (12 accelerometer channels, 6 drives) is controlled on five of its
//! rigid-body motions; the sixth, the rotation about the vertical, is not controlled
//! and is limited.
mod common;

use common::*;
use hertzforge_hal_sim::plants::{NamedPlant, Placement, StandardPlant};
use hertzforge_mimo_random::{
    ControlSpace, KeptLoop, LimitSpec, MimoConfig, MimoError, MimoRandomService, MimoState,
    MimoTripKind, VirtualLimit,
};
use hertzforge_sdm::linalg::{self, Regularization};
use hertzforge_sdm::{MatrixStack, C64};
use std::f64::consts::PI;

fn grid() -> Grid {
    Grid {
        fs_hz: 4096.0,
        nfft: 2048,
        band_hz: (26.0, 150.0),
    }
}

/// The six rigid-body motions from the sensors, `6 x 12`: the pseudo-inverse of the
/// sensors' kinematics (each row `[d, r x d]`).
fn motions(plant: &NamedPlant) -> MatrixStack {
    let g = &plant.geometry;
    let row = |p: &Placement| {
        let r: Vec<f64> = (0..3)
            .map(|k| p.position_m[k] - g.reference_point_m[k])
            .collect();
        let d = p.direction;
        [
            d[0],
            d[1],
            d[2],
            r[1] * d[2] - r[2] * d[1],
            r[2] * d[0] - r[0] * d[2],
            r[0] * d[1] - r[1] * d[0],
        ]
    };
    let mut k = MatrixStack::zeros(1, g.inputs.len(), 6);
    for (i, p) in g.inputs.iter().enumerate() {
        for (j, v) in row(p).iter().enumerate() {
            k.set(0, i, j, C64::new(*v, 0.0));
        }
    }
    linalg::pinv(&k, Regularization::None).unwrap().0
}

fn pick(t: &MatrixStack, rows: &[usize]) -> MatrixStack {
    let mut out = MatrixStack::zeros(1, rows.len(), t.cols());
    for (r, &i) in rows.iter().enumerate() {
        for c in 0..t.cols() {
            out.set(0, r, c, t.get(0, i, c));
        }
    }
    out
}

/// The plate controlled on x, y, z, rx and ry; rz is left out of the reference.
fn five_motions(
    plant: &NamedPlant,
) -> (
    MimoConfig,
    hertzforge_channel_table::ChannelTable,
    MatrixStack,
) {
    let grid = grid();
    let t = motions(plant);
    let (mut cfg, table) = physical_config(plant, &grid, 0.5);
    let t5 = pick(&t, &[0, 1, 2, 3, 4]);
    cfg.reference = reference(linalg::congruence(&t5, &cfg.reference.sdm).unwrap(), &grid);
    cfg.control_space = ControlSpace::Virtual { response: t5 };
    (cfg, table, pick(&t, &[5]))
}

fn limit(label: &str, weights: MatrixStack, ceiling_psd: Vec<f64>) -> VirtualLimit {
    VirtualLimit {
        label: label.into(),
        weights,
        ceiling_psd,
        abort_margin_db: 3.0,
    }
}

/// `loops` loops of a run, each kept, or as many as it takes to end.
fn run(mut svc: MimoRandomService, loops: u64) -> (MimoRandomService, Vec<KeptLoop>) {
    svc.keep_for_record(true);
    svc.run_auto(0).expect("the run engages");
    while svc.state().is_running() && svc.loop_count() < loops {
        svc.loop_tick().expect("a loop");
    }
    let kept = svc.take_kept().loops;
    (svc, kept)
}

/// Every number of the two runs' loops is the same, the wall-clock timing aside.
fn assert_same_loops(a: &[KeptLoop], b: &[KeptLoop]) {
    assert_eq!(a.len(), b.len());
    for (x, y) in a.iter().zip(b) {
        let summary = |k: &KeptLoop| {
            let mut s = k.summary.clone();
            s.timing = Default::default();
            serde_json::to_string(&s).unwrap()
        };
        assert_eq!(summary(x), summary(y));
        assert_eq!(x.drive_full, y.drive_full);
        assert_eq!(x.response_full, y.response_full);
        let bits = |v: &[f64]| v.iter().map(|e| e.to_bits()).collect::<Vec<_>>();
        assert_eq!(bits(&x.error_lines), bits(&y.error_lines));
    }
}

#[test]
fn a_virtual_limit_that_never_acts_leaves_the_run_as_it_was() {
    let p = StandardPlant::RigidPlate12x6.build();
    let (cfg, table, rz) = five_motions(&p);
    let (a, ka) = run(
        service(cfg.clone(), table.clone(), &p, &grid(), "v-none"),
        12,
    );
    let mut with = cfg;
    with.virtual_limits = vec![limit("rz", rz, vec![1e9])];
    let (b, kb) = run(service(with, table, &p, &grid(), "v-idle"), 12);
    assert!(ka.len() >= 12, "{} loops", ka.len());
    assert_same_loops(&ka, &kb);
    assert_eq!(a.setup_hash(), b.setup_hash());
    let trace = b.virtual_limit_trace();
    assert!(trace.loops_acted.iter().all(|&n| n == 0));
    let (lo, hi) = b.band();
    assert!(trace.psd_last[lo..hi].iter().all(|v| *v > 0.0));
    // The limit is in the run's settings, and nothing else there changed.
    let mut c = b.config_json();
    assert_eq!(c["virtual_limits"][0]["label"], "rz");
    c.as_object_mut().unwrap().remove("virtual_limits");
    assert_eq!(c, a.config_json());
}

/// `law` run free and then with rz held 2 dB under what it did, on `held` lines from a
/// third of the way up the band.
fn hold_the_rotation(law: &str, held: usize) {
    let p = StandardPlant::RigidPlate12x6.build();
    let (mut cfg, table, rz) = five_motions(&p);
    cfg.law.id = law.into();
    let (free, _) = run(
        service(
            cfg.clone(),
            table.clone(),
            &p,
            &grid(),
            &format!("v-free-{law}"),
        ),
        30,
    );
    assert!(free.state().is_running(), "{:?}", free.trip());
    let (lo, hi) = free.band();
    // What rz does when nothing holds it, from the identified plant and the drive.
    let natural = {
        let h = linalg::frf_transform(&rz, &exact_frf(&p, &grid()), None).unwrap();
        response_of(&h, free.drive_full_level(), &grid())
    };
    // A ceiling 2 dB under that on the lines held, far above it elsewhere.
    let a = lo + (hi - lo) / 3;
    let b = a + held;
    let ceiling: Vec<f64> = (0..free.lines())
        .map(|l| {
            if (a..b).contains(&l) {
                natural.get(l, 0, 0).re * 10f64.powf(-0.2)
            } else {
                1e9
            }
        })
        .collect();
    let mut with = cfg;
    with.virtual_limits = vec![limit("rz", rz.clone(), ceiling.clone())];
    let (svc, kept) = run(
        service(with, table, &p, &grid(), &format!("v-held-{law}")),
        30,
    );
    assert!(svc.state().is_running(), "{:?}", svc.trip());
    // Every loop's drive, through the plant's exact response, keeps rz under the
    // ceiling to the accuracy of the identified response.
    let h = linalg::frf_transform(&rz, &exact_frf(&p, &grid()), None).unwrap();
    let mut worst = f64::NEG_INFINITY;
    for k in &kept {
        let r = response_of(&h, &k.drive_full, &grid());
        for (l, c) in ceiling.iter().enumerate().take(b).skip(a) {
            worst = worst.max(10.0 * (r.get(l, 0, 0).re / c).log10());
        }
    }
    eprintln!("{law}: rz against its ceiling, worst line of any loop: {worst:.3} dB");
    assert!(worst < 0.25, "{worst} dB over the ceiling");
    // The record: the loops say which limit, on which lines; the trace says how often.
    let last = kept.last().unwrap();
    let acted = &last.summary.guards.virtual_limits;
    assert_eq!(acted.len(), 1);
    assert_eq!(acted[0].label, "rz");
    assert!(acted[0].first_line >= a && acted[0].last_line < b);
    assert!(last.summary.guards.limited_lines >= acted[0].lines);
    let trace = svc.virtual_limit_trace();
    let on = (a..b).filter(|&l| trace.loops_acted[l] > 0).count();
    assert!(on * 10 >= (b - a) * 9, "acted on {on} of {} lines", b - a);
    assert!((lo..a).chain(b..hi).all(|l| trace.loops_acted[l] == 0));
    // The specified motions hold where the limit does not act.
    let n = svc.reference().n();
    let resp = svc.response_full_level().unwrap();
    let rms = |lines: Vec<usize>| {
        let mut e = Vec::new();
        for l in lines {
            for i in 0..n {
                let (m, r) = (resp.get(l, i, i).re, svc.reference().get(l, i, i).re);
                e.push(10.0 * (m / r).log10());
            }
        }
        (e.iter().map(|x| x * x).sum::<f64>() / e.len() as f64).sqrt()
    };
    let (out, inside) = (rms((lo..a).chain(b..hi).collect()), rms((a..b).collect()));
    eprintln!(
        "{law}: specified motions, rms error: {out:.2} dB off the limited lines, {inside:.2} dB on"
    );
    assert!(out < 1.0, "{out}");
}

#[test]
fn a_limited_rotation_stays_under_its_ceiling_and_the_record_says_where_it_acted() {
    hold_the_rotation("pinv_open", 21);
}

#[test]
fn the_default_law_runs_on_with_a_rotation_limited_on_a_few_lines() {
    hold_the_rotation("pinv_closed", 6);
}

/// Weights with a phase, as a filtered or delayed channel has. The held quantity is
/// `w G w^H` with `G = E[x x^H]`: conjugating the weights, or transposing the form,
/// gives another quantity, here one at least 6 dB lower, which a run holding it would
/// report as under the ceiling.
#[test]
fn a_limit_with_complex_weights_holds_the_combination_and_not_its_conjugate() {
    let p = StandardPlant::RigidPlate12x6.build();
    let (mut cfg, table) = physical_config(&p, &grid(), 0.5);
    // Drives largely coherent and a quarter turn apart, so controls are in quadrature.
    let mut quarter = random_drive_sdm(6, &grid(), 0.0, 1);
    let psd = 0.25 / (grid().band_hz.1 - grid().band_hz.0);
    for l in grid().band().0..grid().band().1 {
        for i in 0..6 {
            for j in i..6 {
                let turn = C64::from_polar(1.0, (i as f64 - j as f64) * PI / 2.0);
                let c = if i == j { 1.0 } else { 0.9 };
                quarter.set(l, i, j, turn * (c * psd));
            }
        }
    }
    cfg.reference = reference(
        response_of(&exact_frf(&p, &grid()), &quarter, &grid()),
        &grid(),
    );
    let (free, _) = run(
        service(cfg.clone(), table.clone(), &p, &grid(), "v-complex-free"),
        8,
    );
    assert!(free.state().is_running(), "{:?}", free.trip());
    let (lo, hi) = free.band();
    let h = exact_frf(&p, &grid());
    // The exact density of a combination under a drive, `w (H G H^H) w^H` written out.
    let density = |w: &MatrixStack, g: &hertzforge_sdm::HermitianStack| -> Vec<f64> {
        let r = response_of(&h, g, &grid());
        (0..free.lines())
            .map(|l| {
                let mut s = C64::new(0.0, 0.0);
                for i in 0..w.cols() {
                    for j in 0..w.cols() {
                        s += w.get(0, 0, i) * r.get(l, i, j) * w.get(0, 0, j).conj();
                    }
                }
                s.re
            })
            .collect()
    };
    let conjugate = |w: &MatrixStack| {
        let mut c = w.clone();
        for v in c.data_mut() {
            *v = v.conj();
        }
        c
    };
    let db = |a: f64, b: f64| 10.0 * (a / b).log10();
    let mean = |v: &[f64]| v.iter().sum::<f64>() / v.len() as f64;
    // Two controls in quadrature: of all pairs, the one whose conjugate is furthest below.
    let mut best = (f64::NEG_INFINITY, MatrixStack::zeros(1, 1, 12));
    for i in 0..12 {
        for j in (0..12).filter(|&j| j != i) {
            let mut w = MatrixStack::zeros(1, 1, 12);
            w.set(0, 0, i, C64::new(1.0, 0.0));
            w.set(0, 0, j, C64::new(0.0, 1.0));
            let (a, b) = (
                density(&w, free.drive_full_level()),
                density(&conjugate(&w), free.drive_full_level()),
            );
            let least = (lo..hi)
                .map(|l| db(a[l], b[l]))
                .fold(f64::INFINITY, f64::min);
            if least > best.0 {
                best = (least, w);
            }
        }
    }
    let (apart, w) = best;
    eprintln!("the combination is {apart:.1} dB over its conjugate on its closest line");
    assert!(apart > 6.0, "{apart} dB");

    let natural = density(&w, free.drive_full_level());
    let (a, b) = (lo + (hi - lo) / 3, lo + (hi - lo) / 3 + 6);
    let ceiling: Vec<f64> = natural
        .iter()
        .enumerate()
        .map(|(l, v)| {
            if (a..b).contains(&l) {
                v * 10f64.powf(-0.2)
            } else {
                1e9
            }
        })
        .collect();
    let mut with = cfg;
    with.virtual_limits = vec![limit("quadrature", w.clone(), ceiling.clone())];
    let (svc, kept) = run(service(with, table, &p, &grid(), "v-complex-held"), 12);
    assert!(svc.state().is_running(), "{:?}", svc.trip());
    // Predicted: every loop's drive keeps the combination itself under its ceiling.
    let mut worst = f64::NEG_INFINITY;
    for k in &kept {
        let d = density(&w, &k.drive_full);
        for l in a..b {
            worst = worst.max(db(d[l], ceiling[l]));
        }
    }
    eprintln!("the combination against its ceiling, worst line of any loop: {worst:.3} dB");
    assert!(worst < 0.25, "{worst} dB over the ceiling");
    let trace = svc.virtual_limit_trace();
    assert!((a..b).all(|l| trace.loops_acted[l] > 0));
    // Measured, which the abort judges: over the band, what the last loop read is the
    // combination's density and not its conjugate's.
    let truth = density(&w, &kept.last().unwrap().drive_full);
    let read: Vec<f64> = (lo..hi).map(|l| db(trace.psd_last[l], truth[l])).collect();
    let off = mean(&read);
    eprintln!("measured against exact, mean over the band: {off:.2} dB");
    assert!(off.abs() < 1.5, "{off} dB");
}

/// The rigid plate with one more input, wired to the first control, and no noise.
fn doubled() -> NamedPlant {
    let mut p = StandardPlant::RigidPlate12x6.build();
    let hertzforge_hal_sim::PlantModel::Modal(m) = &mut p.model else {
        panic!("the rigid plate is modal")
    };
    let first: Vec<f64> = m.residual.iter().take(m.n_drives).copied().collect();
    m.residual.extend(first);
    for mode in &mut m.modes {
        let v = mode.output_shape[0];
        mode.output_shape.push(v);
    }
    m.n_inputs += 1;
    p
}

/// The same test twice, the first control `under_db` below its reference at most: held
/// by a limit channel wired to it, and by a one-hot virtual limit. The extra input is
/// measured in both.
fn channel_and_row(under_db: f64, tag: &str) -> [MimoRandomService; 2] {
    let p = doubled();
    let grid = grid();
    let (base, _) = physical_config(&StandardPlant::RigidPlate12x6.build(), &grid, 0.5);
    let table = table(13, 6, &base.controls);
    let c: Vec<f64> = (0..grid.lines())
        .map(|l| (base.reference.sdm.get(l, 0, 0).re * 10f64.powf(-under_db / 10.0)).max(1e-12))
        .collect();
    let mut channel = base.clone();
    channel.limits = vec![LimitSpec {
        channel_index: 13,
        ceiling_psd: c.clone(),
        abort_margin_db: 3.0,
    }];
    let mut one = MatrixStack::zeros(1, 1, 12);
    one.set(0, 0, 0, C64::new(1.0, 0.0));
    let mut row = base;
    row.virtual_limits = vec![limit("first control", one, c)];
    [(channel, "channel"), (row, "row")].map(|(cfg, kind)| {
        MimoRandomService::new(
            cfg,
            table.clone(),
            grid.loop_config(),
            backend(&p, &grid, 0x51_4D_00, 0.0),
            hertzforge_module_abi::StationClass::HertzforgeSim,
            data_root(&format!("v-{tag}-{kind}")),
        )
        .unwrap()
    })
}

#[test]
fn a_one_hot_row_limits_exactly_as_a_limit_channel_does() {
    let [(channel, a), (row, mut b)] = channel_and_row(1.0, "hold").map(|svc| run(svc, 12));
    // Held on many lines for long, the default law keeps asking for the drive the limit
    // takes away until the change cap's divergence abort ends the run: a limit
    // channel's own behavior, and the row's with it, on the same loop.
    let (Some(x), Some(y)) = (channel.trip(), row.trip()) else {
        panic!("both runs trip")
    };
    assert!(
        matches!(x.kind, MimoTripKind::CapDivergence { .. }),
        "{x:?}"
    );
    assert_eq!(x, y);
    let limited: usize = a.iter().map(|k| k.summary.guards.limited_lines).sum();
    assert!(limited > 0, "the limit never acted");
    // The row also says which limit it was; a limit channel's loops do not.
    assert!(b
        .iter()
        .any(|k| !k.summary.guards.virtual_limits.is_empty()));
    for k in &mut b {
        k.summary.guards.virtual_limits.clear();
    }
    assert_same_loops(&a, &b);
}

#[test]
fn a_virtual_limit_past_its_margin_aborts_with_the_drive_at_zero() {
    // 25 dB under the reference: the identification, 20 dB under it, is already past
    // the ceiling and its 3 dB margin.
    let [mut channel, mut row] = channel_and_row(25.0, "abort");
    for svc in [&mut channel, &mut row] {
        let r = svc.run_auto(0);
        assert_eq!(svc.state(), MimoState::Aborted, "{r:?}");
        assert!(svc
            .drive_full_level()
            .data()
            .iter()
            .all(|v| v.norm() == 0.0));
    }
    let (Some(a), Some(b)) = (channel.trip(), row.trip()) else {
        panic!("both runs trip")
    };
    let MimoTripKind::Limit { line, over_db, .. } = &a.kind else {
        panic!("{a:?}")
    };
    assert_eq!(
        b.kind,
        MimoTripKind::VirtualLimit {
            label: "first control".into(),
            line: *line,
            over_db: *over_db
        }
    );
    assert_eq!(a.at_loop, b.at_loop);
    assert!(b.kind.words().contains("first control"));
}

#[test]
fn a_virtual_limit_that_cannot_be_used_is_refused_by_name() {
    let grid = grid();
    let p = StandardPlant::RigidPlate12x6.build();
    let (cfg, _) = physical_config(&p, &grid, 0.5);
    let row = |n: usize, v: f64| MatrixStack::from_vec(1, 1, n, vec![C64::new(v, 0.0); n]).unwrap();
    let refused = |l: Vec<VirtualLimit>, words: &str| {
        let mut c = cfg.clone();
        c.virtual_limits = l;
        let e = c
            .validate(grid.lines(), grid.df())
            .expect_err(words)
            .to_string();
        assert!(e.contains(words), "{e}");
    };
    let good = || limit("rz", row(12, 1.0), vec![1.0]);
    let with = |f: &dyn Fn(&mut VirtualLimit)| {
        let mut l = good();
        f(&mut l);
        vec![l]
    };
    refused(with(&|l| l.label = " ".into()), "no label");
    refused(with(&|l| l.weights = row(11, 1.0)), "one row of 12 weights");
    refused(
        with(&|l| l.weights = MatrixStack::zeros(7, 1, 12)),
        "on one line or",
    );
    refused(with(&|l| l.weights = row(12, f64::NAN)), "finite number");
    refused(
        with(&|l| l.weights = row(12, f64::INFINITY)),
        "finite number",
    );
    refused(with(&|l| l.weights = row(12, 0.0)), "every weight is zero");
    // Finite and not zero, and the level worked out from them is neither: such a limit
    // aborts on a level that is not a number, or never acts.
    for bad in [1e200, 1e-200] {
        refused(
            with(&|l| l.weights = row(12, bad)),
            "too large or too small",
        );
    }
    for bad in [0.0, -1.0, f64::NAN, f64::INFINITY] {
        refused(with(&|l| l.ceiling_psd = vec![bad]), "positive number");
    }
    refused(with(&|l| l.ceiling_psd = vec![1.0; 3]), "3 ceiling values");
    refused(with(&|l| l.abort_margin_db = -1.0), "abort margin");
    refused(vec![good(), good()], "two virtual limits are named \"rz\"");
    let mut c = cfg.clone();
    c.virtual_limits = vec![good()];
    c.validate(grid.lines(), grid.df()).expect("a good limit");
}

/// A virtual limit on the difference of the first and the fourth control.
fn with_difference(tag: &str) -> MimoRandomService {
    let grid = grid();
    let p = StandardPlant::RigidPlate12x6.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    let mut w = MatrixStack::zeros(1, 1, 12);
    w.set(0, 0, 0, C64::new(1.0, 0.0));
    w.set(0, 0, 3, C64::new(-1.0, 0.0));
    cfg.virtual_limits = vec![limit("difference", w, vec![1e9])];
    service(cfg, table, &p, &grid, tag)
}

/// The same, at the identification's gate.
fn at_the_gate(tag: &str) -> MimoRandomService {
    let mut svc = with_difference(tag);
    svc.start().unwrap();
    svc.run_noise_floor().unwrap();
    svc.run_identification().unwrap();
    assert_eq!(svc.state(), MimoState::Gate);
    svc
}

#[test]
fn an_identified_response_that_is_not_a_number_refuses_the_limit() {
    let measured = at_the_gate("v-nan-from");
    let mut set = measured.identification().unwrap().clone();
    let line = measured.band().0 + 5;
    set.frf.set(line, 3, 2, C64::new(f64::NAN, 0.0));
    let mut svc = with_difference("v-nan");
    svc.start().unwrap();
    let e = svc.load_identification(set).unwrap_err();
    assert!(
        e.to_string().contains("virtual limit \"difference\""),
        "{e}"
    );
    // Nothing was adopted: the run is where it was, with no plant and no drive.
    assert_eq!(svc.state(), MimoState::NoiseFloor);
    assert!(svc.identification().is_none());
    assert!(svc
        .drive_full_level()
        .data()
        .iter()
        .all(|v| v.norm() == 0.0));
}

#[test]
fn a_control_a_virtual_limit_reads_is_not_excluded() {
    let mut svc = at_the_gate("v-exclude");
    let e = svc.exclude_controls(&[3], "a test").unwrap_err();
    assert!(
        matches!(&e, MimoError::Blocked(m) if m.contains("difference")),
        "{e}"
    );
    svc.exclude_controls(&[1], "a test").unwrap();
    let w = &svc.config().virtual_limits[0].weights;
    let row: Vec<f64> = (0..w.cols()).map(|c| w.get(0, 0, c).re).collect();
    assert_eq!(
        row,
        [1.0, 0.0, -1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    );
}
