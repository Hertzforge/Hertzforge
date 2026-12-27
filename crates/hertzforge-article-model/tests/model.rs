//! Reading, writing and refusing a model, and the quantities formed from one,
//! against the golden model and values worked out here on their own.

mod common;

use common::{
    changed, golden, golden_dir, golden_partial, header, parts, rebuilt, rebuilt_with, Scratch,
};
use hertzforge_article_model::{
    content_hash, sha256, write, ArticleModel, ModelError, Request, C64,
};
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
fn a_model_is_never_written_among_other_files() {
    let m = golden();
    let scratch = Scratch::new("among");
    let dir = scratch.at("photos");
    std::fs::create_dir_all(&dir).unwrap();
    // What the system hides is nobody's file.
    std::fs::write(dir.join(".hidden"), "x").unwrap();
    std::fs::write(dir.join("photo.txt"), "x").unwrap();
    let refused = write(&dir, header(), rebuilt(&m)).unwrap_err();
    assert!(matches!(refused, ModelError::Exists(_)), "{refused}");
    assert!(!dir.join("model.bin").exists());
    std::fs::remove_file(dir.join("photo.txt")).unwrap();
    write(&dir, header(), rebuilt(&m)).unwrap();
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
fn the_spelling_of_a_number_does_not_change_the_model() {
    let m = golden();
    let text = m.text().replace("1024.0", "1.024e3");
    assert_ne!(text, m.text());
    let again = ArticleModel::from_parts(text, rebuilt(&m).bytes().to_vec()).unwrap();
    assert_eq!(again.header(), m.header());
}

#[test]
fn a_computed_model_names_its_definition_and_no_run() {
    let m = changed(|m| {
        let p = m["provenance"].as_object_mut().unwrap();
        p.remove("run");
        p.insert("made_by".into(), json!("computed"));
        let sha256 = format!("sha256:{}", "0".repeat(64));
        p.insert(
            "converted_from".into(),
            json!({"format": "a definition", "sha256": sha256}),
        );
    })
    .unwrap();
    assert_eq!(
        m.header().provenance.made_by,
        hertzforge_article_model::header::MadeBy::Computed
    );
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
        (
            |m| m["provenance"]["made_by"] = json!("computed"),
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
    header["format_minor"] = json!(3);
    header["levels"][0]["later"] = serde_json::to_value(extra).unwrap();
    header["novel"] = json!({"a": null});
    header["void"] = json!(null);
    let bytes = blocks.bytes().to_vec();
    let newer = parts(header, bytes.clone()).unwrap();
    assert!(newer.is_newer());
    assert_eq!(
        newer.unknown_members(),
        ["levels[0].later", "novel", "void"]
    );
    assert_eq!(newer.response(1).unwrap().frf, m.response(1).unwrap().frf);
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
        assert!(r.measured_every_direction(line) && r.complete[line]);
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
        assert!(r.complete[line] && !r.measured_every_direction(line));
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
    assert_eq!(m.nearest_level((-13.7457 - 5.70802) / 2.0).unwrap(), 0);
    assert!(m.nearest_level(f64::NAN).is_err());
    let tied = changed(|m| m["levels"][0]["reached"]["overall_db"] = json!(-5.70802)).unwrap();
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
    assert!(ask(Some((24.0, 176.0)), Some(-5.70802), &[(1, 1.03664)]).is_inside());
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
        -5.70802
    );
    assert!(!ask(None, Some(f64::NAN), &[]).is_inside());
    let c = ask(None, None, &[(1, 1.0), (2, 0.6), (9, 0.1)]);
    let outside: Vec<_> = c.gauges.iter().map(|g| (g.channel, g.highest)).collect();
    assert_eq!(outside, [(2, Some(0.548743)), (9, None)]);
}

#[test]
fn what_is_not_there_is_named() {
    let m = golden();
    let e = m.response(5).unwrap_err().to_string();
    assert!(e.contains("no level 5"), "{e}");
}

/// A model that cannot be opened is met after a folder was moved or renamed, or when the folder
/// of the run is named and not the one of the model: each says what to do.
#[test]
fn a_folder_that_is_no_model_says_what_to_do() {
    let scratch = Scratch::new("no-model");
    let run = scratch.at("run");
    let why = |at: &std::path::Path| ArticleModel::read(at).unwrap_err().to_string();
    let gone = why(&run);
    assert!(gone.contains("moved, renamed or deleted"), "{gone}");
    golden().copy_to(&run.join("model")).unwrap();
    let outer = why(&run);
    assert!(
        outer.contains("The folder \"model\" inside it is one"),
        "{outer}"
    );
    let empty = scratch.at("empty");
    std::fs::create_dir_all(&empty).unwrap();
    let bare = why(&empty);
    assert!(bare.contains("may not have finished"), "{bare}");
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
    // The quantity is twice the control in size.
    for l in &mut h.levels {
        *l.reached.overall_db.as_mut().unwrap() += 20.0 * 2f64.log10();
    }
    h.validity.highest.overall_db += 20.0 * 2f64.log10();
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
    assert_eq!(m.response(0).unwrap().frf, whole.response(0).unwrap().frf);
}

#[test]
fn the_controlled_quantities_are_the_transformed_ones() {
    let scratch = Scratch::new("controlled");
    let m = partial(&scratch);
    let h = m.controlled_response(0).unwrap().frf;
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

/// The response the partial golden model was made from, as the script has it.
fn truth3(level: usize, f: f64) -> [[C64; 3]; 6] {
    let f0 = [96.0, 95.0, 94.0][level];
    let shape = C64::new(-f * f, 0.0) / C64::new(f0 * f0 - f * f, 2.0 * 0.08 * f0 * f);
    let gains = [
        [1.0, 0.6, 0.2],
        [0.5, -0.4, 0.7],
        [0.3, 0.8, -0.5],
        [0.2, 0.1, 0.9],
        [0.4, -0.7, 0.3],
        [0.6, 0.2, 0.1],
    ];
    let (r, j) = (|x| C64::new(x, 0.0), |x| C64::new(0.0, x));
    let still = [
        [r(0.05), r(0.02), j(0.01)],
        [r(0.03), j(0.04), r(0.02)],
        [r(0.01), r(-0.03), r(0.05)],
        [j(0.02), r(0.01), r(0.03)],
        [r(0.04), r(0.02), r(-0.01)],
        [r(0.01), j(0.05), r(0.02)],
    ];
    std::array::from_fn(|i| std::array::from_fn(|k| shape * gains[i][k] + still[i][k]))
}

/// The three directions its levels play: two inside the virtual drives, and the one
/// neither of them reaches.
fn played() -> [[f64; 3]; 3] {
    let h = 0.5f64.sqrt();
    [
        [0.8, 0.6 * h, 0.6 * h],
        [-0.6, 0.8 * h, 0.8 * h],
        [0.0, h, -h],
    ]
}

/// Drive 3 is silent at level 0 from this line on.
const KNOWN: usize = 10;

/// What the row `i` of a level's response is in each direction played, or `None`
/// where no level knows it.
fn along(level: usize, line: usize, f: f64, i: usize) -> [Option<C64>; 3] {
    let from = [[0, 0, 0], [1, 0, 0], [1, 2, 0]][level];
    std::array::from_fn(|k| {
        let v = played()[k];
        let known = line < KNOWN || from[k] > 0;
        known.then(|| (0..3).map(|d| truth3(from[k], f)[i][d] * v[d]).sum())
    })
}

#[test]
fn a_line_with_a_direction_no_level_knows_is_not_formed() {
    let m = golden_partial();
    let sources = [[-1; 3], [1, -1, -1], [2, 1, -1]];
    for (level, sources) in sources.into_iter().enumerate() {
        let r = m.response(level).unwrap();
        for (line, f) in m.header().grid.frequencies().into_iter().enumerate() {
            assert_eq!(r.complete[line], line < KNOWN, "level {level}, line {line}");
            if !r.complete[line] {
                assert!(r.frf.line(line).iter().all(|x| x.re.is_nan()));
                if level > 0 {
                    assert_eq!(r.line_source(line), sources);
                }
                continue;
            }
            for i in 0..6 {
                let parts = along(level, line, f, i);
                for j in 0..3 {
                    let want: C64 = (0..3).map(|k| parts[k].unwrap() * played()[k][j]).sum();
                    let got = r.frf.get(line, i, j);
                    assert!(
                        (got - want).norm() < 1e-6 * want.norm() + 1e-9,
                        "level {level}, line {line} ({i}, {j}): {got} {want}"
                    );
                }
            }
        }
    }
}

#[test]
fn virtual_drives_are_covered_where_the_drives_are_not() {
    let m = golden_partial();
    let quantities = [[1.0 / 3.0; 3], [0.5, 0.0, -0.5]];
    let all = m.controlled_response(2).unwrap();
    assert_eq!(all.frf.dims(), (20, 2, 2));
    assert_eq!(all.covered, [true; 20]);
    // Level 1 knows one virtual direction of two on the later lines.
    let some = m.controlled_response(1).unwrap();
    for (line, f) in m.header().grid.frequencies().into_iter().enumerate() {
        assert_eq!(some.covered[line], line < KNOWN);
        assert_eq!(some.frf.get(line, 0, 0).re.is_nan(), line >= KNOWN);
        let h = 0.5f64.sqrt();
        for (q, weights) in quantities.iter().enumerate() {
            for (u, t) in [[1.0, 0.0, 0.0], [0.0, h, h]].iter().enumerate() {
                let mut want = C64::new(0.0, 0.0);
                for (i, w) in weights.iter().enumerate() {
                    let parts = along(2, line, f, i);
                    for (v, part) in played().iter().zip(parts) {
                        let inner: f64 = v.iter().zip(t).map(|(a, b)| a * b).sum();
                        if inner.abs() > 1e-12 {
                            want += part.unwrap() * inner * *w;
                        }
                    }
                }
                let got = all.frf.get(line, q, u);
                assert!(
                    (got - want).norm() < 1e-6 * want.norm() + 1e-9,
                    "line {line} ({q}, {u}): {got} {want}"
                );
            }
        }
    }
    let coherence = m.controlled_coherence(2).unwrap();
    assert!(coherence.iter().flatten().all(|&c| c > 0.5 && c <= 1.0));
}

#[test]
fn a_coarser_grid_averages_and_a_finer_one_is_refused() {
    let m = golden();
    for df in [4.0, 12.0, 8.001, 0.0, -8.0, f64::NAN] {
        assert!(m.on_grid(0, df).is_err(), "{df}");
    }
    let same = m.on_grid(1, 8.0).unwrap();
    assert_eq!((same.first_line, &same.covered), (3, &vec![true; 20]));
    assert_eq!(same.frf, m.response(1).unwrap().frf);
    for (a, b) in same.coherence.iter().zip(m.multiple_coherence(1).unwrap()) {
        for (a, b) in a.as_ref().unwrap().iter().zip(b.unwrap()) {
            assert!((a - b).abs() < 1e-9);
        }
    }
    // Two to one, the outer lines at half weight; three to one, all alike. The drive
    // is flat here, so the average of the formed lines is the answer.
    for (times, weights) in [(2, vec![0.25, 0.5, 0.25]), (3, vec![1.0 / 3.0; 3])] {
        for level in [0, 1] {
            let coarse = m.on_grid(level, 8.0 * times as f64).unwrap();
            let fine = m.response(level).unwrap().frf;
            let auto = m.autospectra(level).unwrap();
            let (mut covered, mut ends) = (0, 0);
            for (k, &is) in coarse.covered.iter().enumerate() {
                let center = (coarse.first_line + k) * times;
                // Stored lines are 3 to 22. At an end there is nothing on one side, so the
                // model's own line there is the answer.
                assert!(is, "{center}");
                assert!(!coarse.frf.get(k, 0, 0).re.is_nan());
                assert!(!coarse.coherence[0].as_ref().unwrap()[k].is_nan());
                covered += 1;
                if center == 3 || center == 22 {
                    ends += 1;
                    for i in 0..3 {
                        let at = center - 3;
                        assert!(close(coarse.frf.get(k, i, 1), fine.get(at, i, 1), 1e-9));
                        let own = auto[i].as_ref().unwrap()[at];
                        let got = coarse.autospectra[i].as_ref().unwrap()[k];
                        assert!((got - own).abs() < 1e-12 * own);
                    }
                    continue;
                }
                for i in 0..3 {
                    for j in 0..2 {
                        let at = |o: usize| fine.get(center - 4 + o, i, j) * weights[o];
                        let want: C64 = (0..3).map(at).sum();
                        assert!(close(coarse.frf.get(k, i, j), want, 1e-6), "{center}");
                    }
                    let auto = auto[i].as_ref().unwrap();
                    let want: f64 = (0..3).map(|o| auto[center - 4 + o] * weights[o]).sum();
                    let got = coarse.autospectra[i].as_ref().unwrap()[k];
                    assert!((got - want).abs() < 1e-12 * want);
                }
            }
            assert!(covered >= 5 && ends == 1);
        }
    }
    // A line made from one that is not complete is not covered.
    let coarse = golden_partial().on_grid(2, 16.0).unwrap();
    for (k, &is) in coarse.covered.iter().enumerate() {
        let center = (coarse.first_line + k) * 2;
        // Complete to grid line 12, valid from grid line 4.
        assert_eq!(is, (4..12).contains(&center), "{center}");
    }
}

#[test]
fn an_average_weighs_each_line_by_its_drive() {
    // A drive that varies from line to line: the average of the formed lines is no
    // longer the answer, and that of the stored matrices is.
    let m = golden();
    let (mut h, mut blocks) = (header(), hertzforge_article_model::Blocks::new());
    let (mut drive, mut cross) = (m.drive_matrix(0).unwrap(), m.cross_matrix(0).unwrap());
    for line in 0..20 {
        let gain = 1.0 + (line % 3) as f64;
        // Partly coherent drives, a complex cross term between them.
        drive.set(line, 0, 0, C64::new(2e-4 * gain, 0.0));
        drive.set(line, 1, 1, C64::new(1e-4, 0.0));
        drive.set(line, 0, 1, C64::new(3e-5, 5e-5));
        let t = truth(0, (line + 3) as f64 * 8.0);
        for (i, row) in t.iter().enumerate() {
            for j in 0..2 {
                let x = (0..2).map(|k| row[k] * drive.get(line, k, j)).sum();
                cross.set(line, i, j, x);
            }
        }
    }
    h.levels.truncate(1);
    h.validity.highest.overall_db = h.levels[0].reached.overall_db.unwrap();
    h.validity.highest.gauges = h.levels[0].reached.gauges.clone();
    (h.limits, h.levels[0].limit_mask) = (None, None);
    let r = h.levels[0].random.as_mut().unwrap();
    r.matrices.response = blocks.hermitian(&m.response_matrix(0).unwrap()).unwrap();
    r.matrices.drive = blocks.hermitian(&drive).unwrap();
    r.matrices.cross = blocks.matrix(&cross).unwrap();
    (r.matrices.noise, r.noise_frames) = (None, None);
    h.levels[0].drive_rms_v = (0..2)
        .map(|j| (8.0 * (0..20).map(|b| drive.get(b, j, j).re).sum::<f64>()).sqrt())
        .collect();
    let scratch = Scratch::new("weighted");
    let m = write(&scratch.at("model"), h, blocks).unwrap();
    let (coarse, fine) = (m.on_grid(0, 16.0).unwrap(), m.response(0).unwrap().frf);
    let mut apart = 0.0f64;
    for k in (0..coarse.covered.len()).filter(|&k| coarse.covered[k]) {
        let center = (coarse.first_line + k) * 2 - 3;
        // At an end of the band there is a line on one side only, and the end line is its own.
        if center == 0 || center == 19 {
            continue;
        }
        let w = [0.5, 1.0, 0.5];
        let sum =
            |of: &dyn Fn(usize) -> C64| -> C64 { (0..3).map(|o| of(center - 1 + o) * w[o]).sum() };
        let g = |r, c| sum(&|b| drive.get(b, r, c));
        let det = g(0, 0) * g(1, 1) - g(0, 1) * g(1, 0);
        for i in 0..3 {
            let (x, y) = (sum(&|b| cross.get(b, i, 0)), sum(&|b| cross.get(b, i, 1)));
            let want = [
                (x * g(1, 1) - y * g(1, 0)) / det,
                (y * g(0, 0) - x * g(0, 1)) / det,
            ];
            for (j, &want) in want.iter().enumerate() {
                assert!(close(coarse.frf.get(k, i, j), want, 1e-9), "{center}");
                let plain = sum(&|b| fine.get(b, i, j)) / 2.0;
                apart = apart.max((plain - want).norm());
            }
        }
    }
    assert!(apart > 0.01, "the test could not see a plain average");
}

#[test]
fn the_partial_model_is_written_again_with_the_same_name() {
    let m = golden_partial();
    let scratch = Scratch::new("partial-again");
    let again = write(&scratch.at("model"), m.header().clone(), rebuilt(&m)).unwrap();
    assert_eq!(again.content_hash(), m.content_hash());
    assert_eq!(rebuilt(&again).bytes(), rebuilt(&m).bytes());
}

#[test]
fn every_listed_bad_model_is_refused() {
    let list = std::fs::read_to_string(golden_dir().join("article_model_bad.json")).unwrap();
    let list: Value = serde_json::from_str(&list).unwrap();
    let cases = list["cases"].as_array().unwrap();
    assert!(cases.len() >= 40);
    let nothing =
        json!({"base": "article_model_partial", "set": {"/provenance/software/version": "1"}});
    edited(&nothing).unwrap();
    for case in cases {
        let why = case["why"].as_str().unwrap();
        let e = edited(case).expect_err(why);
        println!("{why}: {e}");
        // Refused for its rule and not because the test left a hash behind.
        let hash = matches!(e, ModelError::Hash { .. });
        assert_eq!(hash, why.ends_with("hash"), "{why}: {e}");
    }
}

/// A list with the values of an object's members in their order is not the object, at any
/// minor version, and the refusal says where it is.
#[test]
fn a_list_is_not_taken_for_an_object() {
    for minor in [0, 1, 2, 3] {
        for (path, list) in [
            ("/identity/unit", json!(["x"])),
            ("/provenance/measured", json!([1.0, 0])),
            ("/levels/1/resonances/0", json!([1, 94.0, 0.08, [1, 1, 1]])),
            ("/surveys/gates", json!([0.063, 0.147, "repeat"])),
        ] {
            let case =
                json!({"base": "article_model", "set": {path: list, "/format_minor": minor}});
            let e = edited(&case).expect_err(path).to_string();
            assert!(
                e.contains("is a list where an object belongs"),
                "{path}: {e}"
            );
            let name = path.rsplit('/').find(|n| n.parse::<usize>().is_err());
            assert!(e.contains(name.unwrap()), "{path}: {e}");
        }
    }
}

/// A reader takes the writer's word for a level's figures, and the writer is held to
/// them.
#[test]
fn a_writer_refuses_figures_the_matrices_do_not_give() {
    let list = std::fs::read_to_string(golden_dir().join("article_model_bad.json")).unwrap();
    let list: Value = serde_json::from_str(&list).unwrap();
    let cases = list["writer_cases"].as_array().unwrap();
    assert_eq!(cases.len(), 3);
    let scratch = Scratch::new("figures");
    for (i, case) in cases.iter().enumerate() {
        let read = edited(case).unwrap();
        let dir = scratch.at(&i.to_string());
        let e = write(&dir, read.header().clone(), rebuilt(&read)).unwrap_err();
        assert!(e.to_string().contains("the matrices give"), "{e}");
        assert!(!dir.join("model.json").exists());
    }
}

/// With no record of its directions, a level knows what its drive matrix drove and no
/// more.
#[test]
fn a_level_with_no_directions_and_a_silent_drive_is_not_complete_there() {
    let m = golden();
    let mut header: Value = serde_json::from_str(m.text()).unwrap();
    let mut bytes = rebuilt(&m).bytes().to_vec();
    let at = &m.header().levels[0].random.as_ref().unwrap().matrices;
    assert!(at.directions.is_none());
    let second = at.drive.offset as usize + 2 * 16;
    bytes[second..second + 8].fill(0);
    // Level 1 carries a direction from it, and may not on that line.
    let e = parts(header.clone(), bytes.clone()).unwrap_err();
    assert!(e.contains("does not know the whole of it"), "{e}");
    let source = m.header().levels[1].random.as_ref().unwrap();
    let source = source.matrices.direction_source.as_ref().unwrap();
    let second = source.offset as usize + 4;
    bytes[second..second + 4].copy_from_slice(&(-1i32).to_le_bytes());
    header["provenance"]["software"]["version"] = json!("1");
    let r = parts(header, bytes).unwrap().response(0).unwrap();
    assert!(!r.complete[0] && r.complete[1..].iter().all(|&c| c));
    assert!(r.frf.line(0).iter().all(|x| x.re.is_nan()));
}

/// A golden model with an edit of the list made to it, as the list says to.
fn edited(case: &Value) -> Result<ArticleModel, ModelError> {
    let dir = golden_dir().join(case["base"].as_str().unwrap());
    let text = std::fs::read_to_string(dir.join("model.json")).unwrap();
    let mut bytes = std::fs::read(dir.join("model.bin")).unwrap();
    if let Some(swap) = case.get("text") {
        let (from, to) = (swap[0].as_str().unwrap(), swap[1].as_str().unwrap());
        assert!(
            text.contains(from),
            "{}: {} does not hold the text {from:?}",
            case["why"],
            dir.join("model.json").display()
        );
        return ArticleModel::from_parts(text.replacen(from, to, 1), bytes);
    }
    for edit in case
        .get("bytes")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let (at, hex) = (
            edit[0].as_u64().unwrap() as usize,
            edit[1].as_str().unwrap(),
        );
        for k in 0..hex.len() / 2 {
            bytes[at + k] = u8::from_str_radix(&hex[2 * k..2 * k + 2], 16).unwrap();
        }
    }
    let mut header: Value = serde_json::from_str(&text).unwrap();
    let none = serde_json::Map::new();
    let set = case.get("set").and_then(Value::as_object).unwrap_or(&none);
    let place = |path: &str| {
        let (parent, name) = path.rsplit_once('/').unwrap();
        (parent.to_string(), name.to_string())
    };
    for (path, value) in set {
        let (parent, name) = place(path);
        match header.pointer_mut(&parent).unwrap() {
            Value::Array(a) => a[name.parse::<usize>().unwrap()] = value.clone(),
            other => other[name.as_str()] = value.clone(),
        }
    }
    for path in case
        .get("remove")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
    {
        let (parent, name) = place(path.as_str().unwrap());
        let at = header.pointer_mut(&parent).unwrap();
        at.as_object_mut().unwrap().remove(&name).unwrap();
    }
    if !set.contains_key("/binary/sha256") {
        header["binary"]["sha256"] = sha256(&bytes).into();
    }
    if !set.contains_key("/content_hash") {
        header["content_hash"] = content_hash(&header.to_string()).unwrap().into();
    }
    ArticleModel::from_parts(header.to_string(), bytes)
}

#[test]
fn a_writer_is_held_to_its_choice_of_delay_and_source() {
    let m = golden_partial();
    let scratch = Scratch::new("choices");
    let refused = |h, blocks, what: &str| {
        let e = write(&scratch.at("model"), h, blocks).expect_err(what);
        assert!(e.to_string().contains(what), "{what}: {e}");
    };
    // Level 2's own fit is weaker than level 1's, so its delay is level 1's.
    let mut h = m.header().clone();
    let d = &mut h.levels[2].random.as_mut().unwrap().delay;
    d.applied_s = d.fitted_s.unwrap();
    refused(h, rebuilt(&m), "levels[2]: applied_s");
    // The pulse has no fit of its own and takes the last random level's.
    let mut h = m.header().clone();
    h.levels[4].delay.as_mut().unwrap().applied_s = 0.0;
    refused(h, rebuilt(&m), "levels[4]: applied_s");
    // Level 2 carries a direction from level 1, and may not call it unknown.
    let h = m.header().clone();
    let at = &h.levels[2].random.as_ref().unwrap().matrices;
    let at = at.direction_source.clone().unwrap();
    let mut source = m.i32s(&at).unwrap();
    assert_eq!(source[3 * KNOWN..][..3], [2, 1, -1]);
    source[3 * KNOWN + 1] = -1;
    let blocks = rebuilt_with(&m, Some((&at, &source)));
    refused(h, blocks, "the whole of it is 1");
    // An array nothing points at.
    let mut blocks = rebuilt(&m);
    blocks.f64s(&[1], &[1.0]).unwrap();
    refused(m.header().clone(), blocks, "the arrays end at");
}

/// A pipe in a file's place would be waited on for ever, and a file grown past what the
/// header says would be read into memory whole.
#[cfg(unix)]
#[test]
fn what_is_not_the_models_own_file_is_refused_unread() {
    let m = golden();
    let scratch = Scratch::new("not_a_file");
    for name in ["model.json", "model.bin"] {
        let dir = scratch.at(&format!("pipe {name}"));
        m.copy_to(&dir).unwrap();
        std::fs::remove_file(dir.join(name)).unwrap();
        let made = std::process::Command::new("mkfifo")
            .arg(dir.join(name))
            .status();
        assert!(made.unwrap().success());
        let e = ArticleModel::read(&dir).unwrap_err().to_string();
        assert!(e.contains("it is not a file"), "{name}: {e}");

        let dir = scratch.at(&format!("grown {name}"));
        m.copy_to(&dir).unwrap();
        let file = std::fs::OpenOptions::new().write(true).open(dir.join(name));
        file.unwrap().set_len(1 << 27).unwrap();
        let e = ArticleModel::read(&dir).unwrap_err().to_string();
        assert!(e.contains("no longer than"), "{name}: {e}");
    }
}
