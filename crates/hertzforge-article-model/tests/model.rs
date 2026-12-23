//! Reading, writing and refusing a model, and the quantities formed from one,
//! against the golden model and values worked out here on their own.

mod common;

use common::{changed, golden, golden_dir, header, parts, rebuilt, Scratch};
use hertzforge_article_model::{write, ArticleModel, ModelError, Request, C64};
use serde_json::{json, Value};

/// The response the golden model was made from, as
/// `schema/make_golden_article_model.py` has it: gauges by drives at one frequency.
fn truth(level: usize, f: f64) -> [[C64; 2]; 3] {
    let (f0, zeta) = [(96.0, 0.08), (94.0, 0.085)][level];
    let shape = C64::new(-f * f, 0.0) / C64::new(f0 * f0 - f * f, 2.0 * zeta * f0 * f);
    let gains = [[1.0, 0.6], [0.5, -0.4], [0.3, 0.8]];
    let still = [
        [C64::new(0.05, 0.0), C64::new(0.02, 0.0)],
        [C64::new(0.03, 0.0), C64::new(0.0, 0.04)],
        [C64::new(0.01, 0.0), C64::new(-0.03, 0.0)],
    ];
    std::array::from_fn(|i| std::array::from_fn(|j| shape * gains[i][j] + still[i][j]))
}

fn close(a: C64, b: C64, tolerance: f64) -> bool {
    (a - b).norm() <= tolerance * b.norm().max(1e-3)
}

#[test]
fn the_golden_model_reads_and_its_hashes_verify() {
    let m = golden();
    assert_eq!(m.header().levels.len(), 2);
    assert_eq!(
        (m.header().gauges().len(), m.header().drives().len()),
        (3, 2)
    );
    assert!(m.unknown_members().is_empty() && !m.is_newer());
    let ledger = hertzforge_article_model::Ledger::read(&golden_dir().join("model_ledger.json"));
    assert_eq!(ledger.unwrap().model, m.content_hash());
}

#[test]
fn a_written_model_reads_back_the_same() {
    let m = golden();
    let scratch = Scratch::new("round-trip");
    let dir = scratch.at("model");
    let written = write(&dir, header(), rebuilt(&m)).unwrap();
    // Another program wrote the golden model: the same content has the same name
    // whichever wrote it.
    assert_eq!(written.content_hash(), m.content_hash());
    assert_ne!(
        written.text(),
        m.text(),
        "the two writers space their JSON alike"
    );
    let read = ArticleModel::read(&dir).unwrap();
    assert_eq!(read.header(), m.header());
    assert_eq!(rebuilt(&read).bytes(), rebuilt(&m).bytes());
    let mut names: Vec<_> = std::fs::read_dir(&dir)
        .unwrap()
        .map(|e| e.unwrap().file_name().into_string().unwrap())
        .collect();
    names.sort();
    assert_eq!(names, ["model.bin", "model.json"]);
}

#[test]
fn a_folder_that_holds_a_model_is_never_written_again() {
    let m = golden();
    let scratch = Scratch::new("again");
    let dir = scratch.at("model");
    write(&dir, header(), rebuilt(&m)).unwrap();
    let before = std::fs::read(dir.join("model.json")).unwrap();
    let mut other = header();
    other.identity.design.name = "Another".into();
    let again = write(&dir, other, rebuilt(&m)).unwrap_err();
    assert!(matches!(again, ModelError::Exists(_)), "{again}");
    assert!(matches!(m.copy_to(&dir), Err(ModelError::Exists(_))));
    assert_eq!(std::fs::read(dir.join("model.json")).unwrap(), before);
}

#[test]
fn a_changed_block_file_or_header_is_refused() {
    let m = golden();
    let scratch = Scratch::new("changed");
    let dir = scratch.at("model");
    m.copy_to(&dir).unwrap();
    let (bin, json) = (dir.join("model.bin"), dir.join("model.json"));
    let bytes = std::fs::read(&bin).unwrap();
    for at in [0, 9, bytes.len() / 2, bytes.len() - 1] {
        let mut changed = bytes.clone();
        changed[at] ^= 1;
        std::fs::write(&bin, changed).unwrap();
        let e = ArticleModel::read(&dir).unwrap_err();
        assert!(
            matches!(
                e,
                ModelError::Hash {
                    what: "model.bin",
                    ..
                }
            ),
            "byte {at}: {e}"
        );
    }
    std::fs::write(&bin, &bytes[..bytes.len() - 8]).unwrap();
    let e = ArticleModel::read(&dir).unwrap_err().to_string();
    assert!(e.contains("cut short"), "{e}");
    std::fs::write(&bin, &bytes).unwrap();

    let text = std::fs::read_to_string(&json).unwrap();
    for (from, to) in [
        ("\"SIM\"", "\"HARDWARE\""),
        ("4.125", "4.126"),
        ("\"001\"", "\"002\""),
    ] {
        std::fs::write(&json, text.replacen(from, to, 1)).unwrap();
        let e = ArticleModel::read(&dir).unwrap_err();
        assert!(
            matches!(
                e,
                ModelError::Hash {
                    what: "model.json",
                    ..
                }
            ),
            "{from}: {e}"
        );
    }
    std::fs::remove_file(&json).unwrap();
    let e = ArticleModel::read(&dir).unwrap_err().to_string();
    assert!(e.contains("not a model"), "{e}");
}

#[test]
fn the_spelling_of_the_header_does_not_change_the_model() {
    let m = golden();
    let text = m
        .text()
        .replace("1024.0", "1.024e3")
        .replace(": 65", ": 65.0");
    assert_ne!(text, m.text());
    let again = ArticleModel::from_parts(text, rebuilt(&m).bytes().to_vec()).unwrap();
    assert_eq!(again.header(), m.header());
}

type Change = fn(&mut Value);

#[test]
fn what_the_format_refuses_is_refused_by_name() {
    let cases: &[(Change, &str)] = &[
        (|m| m["surprise"] = json!(1), "surprise"),
        (
            |m| m["levels"][1]["law"]["odd"] = json!(1),
            "levels[1].law.odd",
        ),
        (|m| m["identity"]["unit"] = Value::Null, "identity.unit"),
        (
            |m| m["format"] = json!("hertzforge-article-model/2"),
            "major version 2",
        ),
        (|m| m["format"] = json!("other/1"), "other/1"),
        (
            |m| m["convention"] = json!("G = E[conj(X) X^T]"),
            "convention",
        ),
        (|m| m["identity"]["unit"]["serial"] = json!(" "), "serial"),
        (
            |m| m["identity"]["setup"]["channels"][1]["channel"] = json!(1),
            "more than once",
        ),
        (
            |m| m["identity"]["setup"]["channels"][1]["direction"] = json!("Q+"),
            "Q+",
        ),
        (
            |m| m["identity"]["setup"]["channels"][3]["units"] = json!("g"),
            "in V",
        ),
        (
            |m| m["provenance"]["parent_model"] = json!("15342742"),
            "parent_model",
        ),
        (
            |m| m["provenance"]["made_by"] = json!("converted"),
            "converted_from",
        ),
        (|m| m["grid"]["band"] = json!([3, 24]), "shape"),
        (|m| m["grid"]["band"] = json!([23, 3]), "grid.band"),
        (|m| m["validity"]["band"] = json!([2, 23]), "validity.band"),
        (|m| m["storage"]["form"] = json!("partial"), "storage.form"),
        (
            |m| m["storage"]["full_gauges"] = json!([1, 2, 4]),
            "channel 4",
        ),
        (|m| m["storage"]["timing_level"] = json!(2), "timing_level"),
        (
            |m| m["surveys"]["reference_level"] = json!(7),
            "reference_level",
        ),
        (
            |m| m["surveys"]["opening"][0]["level"] = json!(9),
            "level 9",
        ),
        (
            |m| m["level_reference"]["rms"] = json!([2.0, 2.0]),
            "level_reference.rms",
        ),
        (
            |m| m["levels"][0]["reached"]["gauges"] = json!([1, 2]),
            "reached.gauges",
        ),
        (
            |m| m["levels"][0]["drive_rms_v"] = json!([1]),
            "drive_rms_v",
        ),
        (
            |m| m["levels"][0]["signal"]["kind"] = json!("pulse"),
            "statistic",
        ),
        (
            |m| m["levels"][0]["random"]["overlap"] = json!(1),
            "overlap",
        ),
        (
            |m| m["levels"][0]["random"]["matrices"]["cross"]["dtype"] = json!("f8"),
            "cross",
        ),
        (
            |m| m["levels"][0]["random"]["matrices"]["cross"]["offset"] = json!(1_000_000),
            "past the end",
        ),
        (
            |m| m["levels"][0]["random"]["matrices"]["cross"]["offset"] = json!(2880),
            "overlaps",
        ),
        (
            |m| m["levels"][0]["random"]["matrices"]["cross"]["length"] = json!(1904),
            "length",
        ),
        (
            |m| m["limits"]["drive"][0]["channel"] = json!(1),
            "limits.drive",
        ),
        (
            |m| m["station_limits"][0]["channel"] = json!(5),
            "station_limits",
        ),
    ];
    for (change, what) in cases {
        let e = changed(change).expect_err(what);
        assert!(e.contains(what), "{what}: {e}");
    }
    changed(|_| {}).unwrap();
}

#[test]
fn a_value_that_is_not_finite_is_refused_and_a_limits_nan_is_not() {
    let m = golden();
    let base: Value = serde_json::from_str(m.text()).unwrap();
    let bytes = rebuilt(&m).bytes().to_vec();
    let at = &m.header().levels[0].random.as_ref().unwrap().matrices.cross;
    for bad in [f64::NAN, f64::INFINITY] {
        let mut bytes = bytes.clone();
        let k = at.offset as usize + 5 * 16 + 8;
        bytes[k..k + 8].copy_from_slice(&bad.to_le_bytes());
        let e = parts(base.clone(), bytes).unwrap_err();
        assert!(e.contains("cross") && e.contains("element 5"), "{e}");
    }
    let limit = |fill: f64| {
        let (mut header, mut blocks) = (base.clone(), rebuilt(&m));
        let mut line = vec![0.012; 20];
        line[3] = fill;
        let at = blocks.f64s(&[20], &line).unwrap();
        let limit = &mut header["limits"]["response"][0];
        limit["spectrum"] = serde_json::to_value(at).unwrap();
        limit.as_object_mut().unwrap().remove("value");
        parts(header, blocks.bytes().to_vec())
    };
    limit(f64::NAN).unwrap();
    assert!(limit(f64::INFINITY).unwrap_err().contains("not finite"));
}

#[test]
fn a_later_minor_version_is_read_and_says_what_it_ignored() {
    let m = golden();
    let mut blocks = rebuilt(&m);
    let extra = blocks.f64s(&[2], &[1.0, 2.0]).unwrap();
    let mut header: Value = serde_json::from_str(m.text()).unwrap();
    header["format_minor"] = json!(1);
    header["levels"][0]["later"] = serde_json::to_value(extra).unwrap();
    header["novel"] = json!({"a": null});
    let bytes = blocks.bytes().to_vec();
    let newer = parts(header, bytes.clone()).unwrap();
    assert!(newer.is_newer());
    assert_eq!(newer.unknown_members(), ["levels[0].later", "novel"]);
    assert_eq!(newer.response(1).unwrap(), m.response(1).unwrap());
    // A copy keeps them, and the name.
    let scratch = Scratch::new("newer");
    newer.copy_to(&scratch.at("copy")).unwrap();
    let copy = ArticleModel::read(&scratch.at("copy")).unwrap();
    assert_eq!(copy.text(), newer.text());
    // They are under the hash all the same.
    let text = newer.text().replace("\"novel\"", "\"n0vel\"");
    let e = ArticleModel::from_parts(text, bytes).unwrap_err();
    assert!(matches!(e, ModelError::Hash { .. }), "{e}");
}

#[test]
fn the_writer_refuses_a_model_that_contradicts_itself() {
    type Edit = fn(&mut hertzforge_article_model::Header);
    let cases: &[(Edit, &str)] = &[
        (|h| h.grid.sample_rate_hz = 2048.0, "grid.df_hz"),
        (
            |h| h.validity.highest.overall_db = 0.0,
            "highest.overall_db",
        ),
        (
            |h| h.validity.highest.gauges[1] = Some(9.0),
            "highest.gauges[1]",
        ),
        (|h| h.surveys.gates.current_below = 0.5, "gates"),
        (|h| h.surveys.reference_level = 1, "reference level"),
        (
            |h| h.levels[0].random.as_mut().unwrap().delay.applied_s = 1e-3,
            "timing level",
        ),
        (
            |h| h.levels[1].random.as_mut().unwrap().direction_floor = Some(1e-6),
            "floor",
        ),
        (
            |h| h.levels[0].time_at_level_s = f64::NAN,
            "time_at_level_s",
        ),
    ];
    let scratch = Scratch::new("contradiction");
    let m = golden();
    for (i, (edit, what)) in cases.iter().enumerate() {
        let mut h = header();
        edit(&mut h);
        let dir = scratch.at(&i.to_string());
        let e = write(&dir, h, rebuilt(&m)).expect_err(what).to_string();
        assert!(e.contains(what) || e.contains("f64"), "{what}: {e}");
        assert!(!dir.join("model.json").exists() && !dir.join("model.bin").exists());
    }
}

#[test]
fn a_level_that_measured_everything_gives_the_known_response() {
    let m = golden();
    let r = m.response(0).unwrap();
    assert_eq!(r.frf.dims(), (20, 3, 2));
    for (line, f) in m.header().grid.frequencies().into_iter().enumerate() {
        assert!(r.measured_every_direction(line) && !r.incomplete[line]);
        for (i, row) in truth(0, f).iter().enumerate() {
            for (j, &want) in row.iter().enumerate() {
                let got = r.frf.get(line, i, j);
                assert!(
                    close(got, want, 1e-9),
                    "line {line} ({i}, {j}): {got} {want}"
                );
            }
        }
    }
}

#[test]
fn a_carried_direction_comes_from_the_level_that_measured_it() {
    let m = golden();
    let r = m.response(1).unwrap();
    // The strong direction of level 1, as the golden model's script has it.
    let v = [C64::new(0.8, 0.0), C64::new(0.0, 0.6)];
    let mut furthest = 0.0f64;
    let own = m.aligned_cross(1).unwrap();
    let drive = m.drive_matrix(1).unwrap();
    for (line, f) in m.header().grid.frequencies().into_iter().enumerate() {
        assert_eq!(r.line_source(line), [1, 0]);
        assert_eq!(r.measured(line), [true, false]);
        assert!(!r.incomplete[line] && !r.measured_every_direction(line));
        let (here, below) = (truth(1, f), truth(0, f));
        // The level's own H1 by Cramer's rule, which is wrong in the weak direction.
        let (a, b, d) = (
            drive.get(line, 0, 0),
            drive.get(line, 0, 1),
            drive.get(line, 1, 1),
        );
        let det = a * d - b * b.conj();
        for i in 0..3 {
            for j in 0..2 {
                let through: C64 = (0..2).map(|k| (here[i][k] - below[i][k]) * v[k]).sum();
                let want = below[i][j] + through * v[j].conj();
                let got = r.frf.get(line, i, j);
                assert!(
                    close(got, want, 1e-9),
                    "line {line} ({i}, {j}): {got} {want}"
                );
                let (x, y) = (own.get(line, i, 0), own.get(line, i, 1));
                let h1 = [(x * d - y * b.conj()) / det, (y * a - x * b) / det];
                furthest = furthest.max((h1[j] - want).norm());
            }
        }
    }
    assert!(
        furthest > 0.1,
        "the test could not see a reader that ignores the record"
    );
}

#[test]
fn coherence_is_what_the_noise_leaves() {
    let m = golden();
    let (coherence, auto) = (m.multiple_coherence(0).unwrap(), m.autospectra(0).unwrap());
    let ordinary = m.ordinary_coherence(0).unwrap();
    let noise = m.noise_autospectra(0).unwrap();
    for (i, floor) in [1e-8, 2e-8, 1e-8].into_iter().enumerate() {
        let (c, g) = (coherence[i].as_ref().unwrap(), auto[i].as_ref().unwrap());
        assert_eq!(noise[i].as_ref().unwrap()[0], floor);
        for (line, f) in m.header().grid.frequencies().into_iter().enumerate() {
            // Level 0 drives both drives alike and apart, at 1.25e-4 V^2/Hz.
            let row = truth(0, f)[i];
            let parts = row.map(|h| 1.25e-4 * h.norm_sqr());
            let whole = parts[0] + parts[1] + floor;
            assert!((g[line] - whole).abs() < 1e-9 * whole);
            assert!((c[line] - (1.0 - floor / whole)).abs() < 1e-9);
            for (j, part) in parts.iter().enumerate() {
                let got = ordinary[i].as_ref().unwrap()[line * 2 + j];
                assert!((got - part / whole).abs() < 1e-9);
            }
        }
    }
}

#[test]
fn the_level_to_read_and_what_it_covers() {
    let m = golden();
    assert_eq!(m.highest_level().unwrap(), 1);
    assert_eq!(m.nearest_level(-40.0).unwrap(), 0);
    assert_eq!(m.nearest_level(-13.0).unwrap(), 0);
    assert_eq!(m.nearest_level(-6.0).unwrap(), 1);
    assert_eq!(m.nearest_level((-13.7457 - 5.70795) / 2.0).unwrap(), 0);
    assert!(m.nearest_level(f64::NAN).is_err());
    let tied = changed(|m| m["levels"][0]["reached"]["overall_db"] = json!(-5.70795)).unwrap();
    assert_eq!(tied.highest_level().unwrap(), 1);
    assert_eq!(tied.nearest_level(-20.0).unwrap(), 1);

    assert_eq!(m.valid_band_hz(), (24.0, 176.0));
    let ask = |band_hz, overall_db, gauges: &[(u32, f64)]| {
        m.coverage(&Request {
            band_hz,
            overall_db,
            gauges: gauges.to_vec(),
        })
    };
    assert!(ask(None, None, &[]).is_inside());
    assert!(ask(Some((24.0, 176.0)), Some(-5.70795), &[(1, 1.03665)]).is_inside());
    for band in [
        (20.0, 100.0),
        (30.0, 177.0),
        (f64::NAN, 100.0),
        (100.0, 50.0),
    ] {
        let c = ask(Some(band), None, &[]);
        assert_eq!(c.band_hz.unwrap().measured, (24.0, 176.0));
    }
    assert_eq!(
        ask(None, Some(-5.0), &[]).overall_db.unwrap().measured,
        -5.70795
    );
    assert!(!ask(None, Some(f64::NAN), &[]).is_inside());
    let c = ask(None, None, &[(1, 1.0), (2, 0.6), (9, 0.1)]);
    let outside: Vec<_> = c.gauges.iter().map(|g| (g.channel, g.highest)).collect();
    assert_eq!(outside, [(2, Some(0.548727)), (9, None)]);
}

#[test]
fn what_is_not_there_is_named() {
    let m = golden();
    let e = m.response(5).unwrap_err().to_string();
    assert!(e.contains("no level 5"), "{e}");
}

/// The golden model with only its control in the full matrix, its second gauge on
/// the diagonal and its third with no autospectrum, controlled through both
/// transformations.
fn partial(scratch: &Scratch) -> ArticleModel {
    let m = golden();
    let (mut h, mut blocks) = (header(), hertzforge_article_model::Blocks::new());
    h.levels.truncate(1);
    h.validity.highest.overall_db = h.levels[0].reached.overall_db.unwrap();
    h.validity.highest.gauges = h.levels[0].reached.gauges.clone();
    h.limits = None;
    h.levels[0].limit_mask = None;
    h.storage.form = hertzforge_article_model::header::StorageForm::Partial;
    (h.storage.full_gauges, h.storage.diagonal_gauges) = (vec![1], vec![2]);
    let auto = m.autospectra(0).unwrap();
    let full: Vec<C64> = auto[0]
        .iter()
        .flatten()
        .map(|&x| C64::new(x, 0.0))
        .collect();
    let r = h.levels[0].random.as_mut().unwrap();
    r.matrices.response = blocks.c64s(&[20, 1], &full).unwrap();
    r.matrices.response_diagonal = Some(blocks.f64s(&[20, 1], auto[1].as_ref().unwrap()).unwrap());
    r.matrices.drive = blocks.hermitian(&m.drive_matrix(0).unwrap()).unwrap();
    r.matrices.cross = blocks.matrix(&m.cross_matrix(0).unwrap()).unwrap();
    (r.matrices.noise, r.noise_frames) = (None, None);
    let c = |re, im| C64::new(re, im);
    h.identity.setup.transformations = Some(hertzforge_article_model::header::Transformations {
        response: Some(hertzforge_article_model::header::ResponseTransformation {
            rows: vec!["Z".into()],
            units: vec!["g".into()],
            columns: vec![1],
            values: blocks.c64s(&[1, 1, 1], &[c(0.0, 2.0)]).unwrap(),
        }),
        drive: Some(hertzforge_article_model::header::DriveTransformation {
            // Not in the drives' order, on purpose.
            rows: vec![5, 4],
            columns: vec!["both".into()],
            values: blocks
                .c64s(&[1, 2, 1], &[c(0.0, 1.0), c(3.0, 0.0)])
                .unwrap(),
        }),
    });
    write(&scratch.at("model"), h, blocks).unwrap()
}

#[test]
fn a_gauge_with_no_autospectrum_has_no_coherence() {
    let scratch = Scratch::new("no-autospectrum");
    let (m, whole) = (partial(&scratch), golden());
    let (some, all) = (
        m.multiple_coherence(0).unwrap(),
        whole.multiple_coherence(0).unwrap(),
    );
    assert_eq!(some[..2], all[..2]);
    assert_eq!(some[2], None);
    assert_eq!(m.ordinary_coherence(0).unwrap()[2], None);
    assert_eq!(m.noise_autospectra(0).unwrap(), [None, None, None]);
    // The response needs no autospectrum.
    assert_eq!(m.response(0).unwrap(), whole.response(0).unwrap());
}

#[test]
fn the_controlled_quantities_are_the_transformed_ones() {
    let scratch = Scratch::new("controlled");
    let m = partial(&scratch);
    let h = m.controlled_response(&m.response(0).unwrap().frf).unwrap();
    let auto = m.autospectra(0).unwrap()[0].clone().unwrap();
    assert_eq!(h.dims(), (20, 1, 1));
    for (line, f) in m.header().grid.frequencies().into_iter().enumerate() {
        let [a, b] = truth(0, f)[0];
        // Drive 4 takes 3 and drive 5 takes j; the quantity is 2j times the control.
        let want = C64::new(0.0, 2.0) * (a * 3.0 + b * C64::new(0.0, 1.0));
        assert!(close(h.get(line, 0, 0), want, 1e-9), "line {line}");
        let g = m.controlled_autospectra(0).unwrap()[0][line];
        assert!((g - 4.0 * auto[line]).abs() < 1e-12 * g);
    }
    let (c, plain) = (
        m.controlled_coherence(0).unwrap(),
        m.multiple_coherence(0).unwrap(),
    );
    for (a, b) in c[0].iter().zip(plain[0].as_ref().unwrap()) {
        assert!((a - b).abs() < 1e-12);
    }
}
