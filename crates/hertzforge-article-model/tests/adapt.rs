//! A stored level on a module's own lines, against a resonance known exactly.

mod common;

use common::{golden, golden_partial, header, Scratch};
use hertzforge_article_model::adapt::{AdaptError, ModuleGrid, Reading, WantedLevel};
use hertzforge_article_model::{write, ArticleModel, Blocks, HermitianStack, MatrixStack, C64};
use std::f64::consts::PI;

const F0: f64 = 400.0;

/// One resonance at `F0` over a stiff rest, its half-power bandwidth `b` Hz.
fn mode(f: f64, b: f64) -> C64 {
    C64::new(0.2, 0.0) + C64::new(0.0, -F0 * b) / C64::new(F0 * F0 - f * f, f * b)
}

/// A model of one gauge and one drive, `df` Hz apart from 100 to 900 Hz, whose
/// response is `mode`. With `late`, a second and higher level of the same response was
/// recorded that many seconds late, with the delay stated.
fn model(scratch: &Scratch, df: f64, b: f64, late: f64, table: bool) -> ArticleModel {
    let (lo, hi) = ((100.0 / df) as usize, (900.0 / df) as usize + 1);
    let n = hi - lo;
    let mut h = header();
    let mut blocks = Blocks::new();
    // One level's matrices, coherence falling from 0.99 to 0.9 over the band.
    let level = |power: f64, late: f64| {
        let (mut rr, mut dd, mut rd) = (
            HermitianStack::zeros(n, 1),
            HermitianStack::zeros(n, 1),
            MatrixStack::zeros(n, 1, 1),
        );
        for k in 0..n {
            let f = (lo + k) as f64 * df;
            let x = mode(f, b);
            let coherence = 0.99 - 0.09 * k as f64 / n as f64;
            dd.set(k, 0, 0, C64::new(power, 0.0));
            rr.set(k, 0, 0, C64::new(power * x.norm_sqr() / coherence, 0.0));
            rd.set(k, 0, 0, x * C64::from_polar(power, -2.0 * PI * f * late));
        }
        (rr, dd, rd)
    };
    let rms = |g: &HermitianStack| ((0..n).map(|k| g.get(k, 0, 0).re).sum::<f64>() * df).sqrt();
    let channels = &mut h.identity.setup.channels;
    channels.retain(|r| r.channel == 1 || r.channel == 4);
    h.identity.setup.declared = None;
    (h.grid.df_hz, h.grid.band, h.grid.frame_length) = (df, [lo, hi], (2048.0 / df) as usize);
    (h.grid.sample_rate_hz, h.grid.lines) = (2048.0, (1024.0 / df) as usize + 1);
    h.storage.full_gauges = vec![1];
    h.levels.truncate(1);
    (h.limits, h.station_limits) = (None, None);
    h.surveys.opening = None;
    h.surveys.repeat_reading = None;
    h.surveys.closing = None;
    h.surveys.closing_reading = None;
    h.surveys.gates = Default::default();
    let mut played = vec![(1e-4, 0.0)];
    if late != 0.0 {
        played.push((4e-4, late));
    }
    let first = h.levels[0].clone();
    h.levels.clear();
    for (power, late) in played {
        let (rr, dd, rd) = level(power, late);
        let mut l = first.clone();
        l.limit_mask = None;
        l.drive_rms_v = vec![rms(&dd)];
        l.reached.gauges = vec![Some(rms(&rr))];
        l.reached.overall_db = Some(20.0 * (rms(&rr) / h.level_reference.rms[0]).log10());
        match (&mut l.resonances, table) {
            (Some(t), true) => {
                (t[0].f_hz, t[0].damping_ratio) = (F0, b / (2.0 * F0));
                t[0].peak_response = vec![Some(1.0)];
            }
            (t, _) => *t = None,
        }
        h.validity.highest.overall_db = l.reached.overall_db.unwrap();
        h.validity.highest.gauges = l.reached.gauges.clone();
        let r = l.random.as_mut().unwrap();
        (r.delay.applied_s, r.noise_frames, r.matrices.noise) = (late, None, None);
        if late != 0.0 {
            (r.delay.fitted_s, r.delay.strength) = (Some(late), Some(1.0));
        }
        r.matrices.response = blocks.hermitian(&rr).unwrap();
        r.matrices.drive = blocks.hermitian(&dd).unwrap();
        r.matrices.cross = blocks.matrix(&rd).unwrap();
        h.levels.push(l);
    }
    h.validity.band = [lo, hi];
    write(&scratch.at("model"), h, blocks).unwrap()
}

fn grid(df_hz: f64, lo_hz: f64, hi_hz: f64) -> ModuleGrid {
    let band = (
        (lo_hz / df_hz).round() as usize,
        (hi_hz / df_hz).round() as usize + 1,
    );
    ModuleGrid { df_hz, band }
}

#[test]
fn a_known_resonance_on_a_finer_grid_is_the_resonance() {
    let scratch = Scratch::new("finer");
    // Twenty lines to the bandwidth, and lines four times as close, which fall on the
    // model's own every fourth time.
    let m = model(&scratch, 2.0, 40.0, 0.0, false);
    let a = m
        .adapted(WantedLevel::Highest, grid(0.5, 200.0, 800.0))
        .unwrap()
        .whole(&m)
        .unwrap();
    assert_eq!((a.level, a.reading), (0, Reading::Between));
    let one = a.single_drive(&m, 1).unwrap();
    assert!(one.measured.iter().all(|m| *m));
    let peak = one.h.iter().map(|h| h.norm()).fold(0.0, f64::max);
    let coherence = one.coherence.unwrap();
    for (k, h) in one.h.iter().enumerate() {
        let f = 200.0 + 0.5 * k as f64;
        let want = mode(f, 40.0);
        assert!((h - want).norm() < 3e-3 * peak, "{f} Hz: {h} {want}");
        if k % 4 == 0 {
            assert!((h - want).norm() < 1e-12, "a stored line is read as it is");
        }
        let (below, above) = ((f / 2.0).floor() * 2.0, (f / 2.0).ceil() * 2.0);
        // No louder than the louder of the two lines it is between.
        let most = mode(below, 40.0).norm().max(mode(above, 40.0).norm());
        assert!(h.norm() <= most + 1e-12);
        let own = 0.99 - 0.09 * (above - 100.0) / 2.0 / 401.0;
        assert!((coherence[k] - own).abs() < 1e-9, "the lower of the two");
    }
}

#[test]
fn no_peak_appears_between_two_lines() {
    let scratch = Scratch::new("no-peak");
    let m = model(&scratch, 2.0, 7.0, 0.0, false);
    let count = |h: &[C64]| {
        let p: Vec<f64> = h.iter().map(|x| x.norm()).collect();
        p.windows(3).filter(|w| w[1] > w[0] && w[1] >= w[2]).count()
    };
    // A spacing that shares no line with the model's near the peak.
    for df in [0.3, 0.77, 1.9, 3.1] {
        let a = m
            .adapted(WantedLevel::Highest, grid(df, 150.0, 850.0))
            .unwrap();
        assert_eq!(count(&a.single_drive(&m, 1).unwrap().h), 1, "{df}");
    }
}

#[test]
fn a_known_resonance_on_a_coarser_grid_is_the_guides_average() {
    let scratch = Scratch::new("coarser");
    let m = model(&scratch, 1.0, 40.0, 0.0, false);
    let a = m
        .adapted(WantedLevel::Number(0), grid(4.0, 200.0, 800.0))
        .unwrap()
        .whole(&m)
        .unwrap();
    assert_eq!(a.reading, Reading::Averaged);
    let on = m.on_grid(0, 4.0).unwrap();
    for k in 0..a.covered.len() {
        let line = 50 + k;
        let f = line as f64 * 4.0;
        assert_eq!(a.frf.line(k), on.frf.line(line - on.first_line));
        assert!((a.frf.get(k, 0, 0) - mode(f, 40.0)).norm() < 0.02, "{f} Hz");
        assert!(a.measured(k));
    }
    // The model's own lines are read as they are.
    let own = m
        .adapted(WantedLevel::Highest, grid(1.0, 200.0, 800.0))
        .unwrap();
    assert_eq!(own.reading, Reading::Own);
    assert!((own.frf.get(200, 0, 0) - mode(400.0, 40.0)).norm() < 1e-12);
}

#[test]
fn a_delay_is_out_before_anything_is_read_between_lines() {
    let scratch = Scratch::new("late");
    // Most of a turn from one line to the next: left in, half way would be near zero.
    let late = 0.4 / 2.0;
    let m = model(&scratch, 2.0, 40.0, late, false);
    let a = m
        .adapted(WantedLevel::Highest, grid(1.0, 200.0, 800.0))
        .unwrap();
    assert_eq!(a.level, 1);
    for k in 0..a.covered.len() {
        let want = mode(200.0 + k as f64, 40.0);
        assert!((a.frf.get(k, 0, 0) - want).norm() < 0.01);
    }
}

#[test]
fn a_resonance_the_models_lines_do_not_hold_is_refused_between_them_only() {
    let scratch = Scratch::new("narrow");
    // Two and a half lines to the bandwidth, with no table: the peaks say it.
    for (name, table) in [("a", false), ("b", true)] {
        let scratch = Scratch::new(&format!("narrow-{name}"));
        let m = model(&scratch, 2.0, 5.0, 0.0, table);
        let e = m
            .adapted(WantedLevel::Highest, grid(0.5, 200.0, 800.0))
            .unwrap_err();
        assert_eq!(e.name(), "model_resolution");
        assert!(
            e.to_string()
                .contains("Give the test lines 2 Hz apart or a whole multiple"),
            "{e}"
        );
        let AdaptError::Resolution {
            f_hz, bandwidth_hz, ..
        } = e
        else {
            panic!("{e}")
        };
        assert!((f_hz - F0).abs() <= 2.0 && bandwidth_hz < 6.0, "{e}");
        // Away from it, and on the model's own lines or every second one, nothing is
        // read between lines that do not hold it.
        m.adapted(WantedLevel::Highest, grid(0.5, 500.0, 800.0))
            .unwrap();
        m.adapted(WantedLevel::Highest, grid(2.0, 200.0, 800.0))
            .unwrap();
        m.adapted(WantedLevel::Highest, grid(4.0, 200.0, 800.0))
            .unwrap();
    }
    // A table's resonance is refused by even where the response hides it.
    let mut h = model(&scratch, 2.0, 40.0, 0.0, true);
    assert!(h
        .adapted(WantedLevel::Highest, grid(0.5, 200.0, 800.0))
        .is_ok());
    let mut hidden = h.header().clone();
    hidden.levels[0].resonances.as_mut().unwrap()[0].damping_ratio = 0.003;
    h = write(&scratch.at("hidden"), hidden, common::rebuilt(&h)).unwrap();
    let e = h
        .adapted(WantedLevel::Highest, grid(0.5, 200.0, 800.0))
        .unwrap_err();
    assert!(e.to_string().contains("bandwidth is 2.40 Hz"), "{e}");
}

#[test]
fn a_band_the_model_does_not_cover_is_refused_by_name() {
    let scratch = Scratch::new("band");
    let m = model(&scratch, 2.0, 40.0, 0.0, false);
    // Part of it: the lines are said to be unknown, and a stand-in is refused.
    for df in [2.0, 0.5, 4.0] {
        let g = grid(df, 700.0, 1000.0);
        let a = m.adapted(WantedLevel::Highest, g).unwrap();
        let known = a.covered.iter().filter(|c| **c).count();
        assert!(known > 0 && known < a.covered.len(), "{df}");
        let last = a.covered.len() - 1;
        assert!(a.frf.get(last, 0, 0).re.is_nan());
        assert_eq!(a.line_source(last), [-1]);
        let one = a.single_drive(&m, 1).unwrap();
        assert!(!one.measured[last] && one.coherence.unwrap()[last].is_nan());
        let e = a.whole(&m).unwrap_err();
        assert_eq!(e.name(), "model_incomplete_lines");
        let first = 900.0 + df;
        let words = e.to_string();
        assert!(
            words.contains(&format!(": from {first} to 1000 Hz.")),
            "{e}"
        );
        assert!(
            words.contains("measured from 100 to 900 Hz: give the test"),
            "{e}"
        );
    }
    // The model's own band on wider lines: its end lines are the model's own.
    for df in [4.0, 10.0, 20.0] {
        let g = grid(df, 100.0, 900.0);
        let a = m.adapted(WantedLevel::Highest, g).unwrap().whole(&m);
        let a = a.unwrap_or_else(|e| panic!("{df}: {e}"));
        let own = m.response(a.level).unwrap().frf;
        for (line, at) in [(0, 0), (a.covered.len() - 1, own.lines() - 1)] {
            assert!((a.frf.get(line, 0, 0) - own.get(at, 0, 0)).norm() < 1e-9);
            assert!(a.measured(line));
        }
    }
    // One line too many at each end: the two are named, and no band is said twice.
    let e = m
        .adapted(WantedLevel::Highest, grid(4.0, 96.0, 904.0))
        .unwrap()
        .whole(&m)
        .unwrap_err()
        .to_string();
    assert!(
        e.contains("on 2 of the test's 203 lines: at 96 Hz and at 904 Hz."),
        "{e}"
    );
    // None of it.
    for df in [2.0, 0.5, 4.0, 3000.0] {
        let e = m
            .adapted(WantedLevel::Highest, grid(df, 950.0, 1000.0))
            .unwrap_err();
        assert_eq!(e.name(), "model_incomplete_lines", "{df}: {e}");
    }
}

#[test]
fn a_level_that_is_not_stored_is_refused_and_a_carried_direction_is_said_to_be() {
    let m = golden();
    let g = ModuleGrid {
        df_hz: 8.0,
        band: (4, 20),
    };
    let e = m.adapted(WantedLevel::Number(2), g).unwrap_err();
    assert_eq!(e.name(), "model_level");
    assert!(e.to_string().contains("level 2 is not stored"), "{e}");
    let e = m.adapted(WantedLevel::Nearest(f64::NAN), g).unwrap_err();
    assert_eq!(e.name(), "model_level");
    assert_eq!(m.adapted(WantedLevel::Nearest(-14.0), g).unwrap().level, 0);
    // Level 1 carries its weak direction from level 0 on every line.
    let a = m.adapted(WantedLevel::Highest, g).unwrap();
    let from = m.response(1).unwrap();
    for k in 0..a.covered.len() {
        assert_eq!(a.line_source(k), from.line_source(k + 1));
        assert_eq!(a.measured(k), from.measured_every_direction(k + 1));
    }
    assert!((0..a.covered.len()).any(|k| !a.measured(k)));
    // A line made of two says the earlier level of the two.
    let half = ModuleGrid {
        df_hz: 4.0,
        band: (8, 40),
    };
    if let Ok(a) = m.adapted(WantedLevel::Highest, half) {
        for k in 0..a.covered.len() {
            let (lo, hi) = ((8 + k) / 2 - 3, (8 + k).div_ceil(2) - 3);
            let want = from.source[lo * 2 + 1].min(from.source[hi * 2 + 1]);
            assert_eq!(a.line_source(k)[1], want);
        }
    }
    // A single-shaker test does not read a model of two drives.
    assert_eq!(a.single_drive(&m, 1).unwrap_err(), AdaptError::Drives(2));
    // Not a random level.
    let p = golden_partial();
    let sine = (0..p.header().levels.len()).find(|&k| p.random(k).is_err());
    let e = p
        .adapted(WantedLevel::Number(sine.unwrap()), g)
        .unwrap_err();
    assert_eq!(e.name(), "model_level");
}
