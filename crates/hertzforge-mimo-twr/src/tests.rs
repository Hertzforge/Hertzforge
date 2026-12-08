use crate::*;
use hertzforge_sdm::{MatrixStack, C64};

/// One change to a good value, for a table of refusals.
type Edit<T> = Box<dyn Fn(&mut T)>;

const N: usize = 1024;
const LINES: usize = 9;

fn setup() -> Setup {
    let (nc, nd, nl) = (2, 2, 1);
    Setup {
        controls: nc,
        drives: nd,
        limits: nl,
        fs_hz: 1024.0,
        record_len: N,
        section_start: 128,
        section_len: 768,
        shape: MimoShape::Square,
        band_lo_hz: 10.0,
        band_hi_hz: 400.0,
        drive_ceiling_v: vec![5.0; nd],
        model: Model {
            grid_df_hz: 64.0,
            response: MatrixStack::identity(LINES, 2),
            limit_response: MatrixStack::zeros(LINES, nl, nd),
            coherence: vec![0.9; nc * LINES],
            limit_coherence: vec![0.9; nl * LINES],
            trusted: vec![true; nc * LINES],
            coherence_floor: Some(0.8),
            condition: vec![1.0; LINES],
        },
        identification_level_db: Some(-20.0),
        weights: vec![1.0; nc],
        limit_bounds: vec![LimitBound {
            peak: Some(3.0),
            running_rms: None,
            rms_window_s: 0.1,
        }],
        tolerance: Tolerance {
            gate_pct: vec![10.0; nc],
            envelope_alarm_frac: 0.25,
            envelope_abort_frac: 0.5,
        },
        ladder_db: crate::limits::DEFAULT_LADDER_DB.to_vec(),
        segmenting: None,
    }
}

fn refused(s: &Setup) -> &'static str {
    s.validate().unwrap_err().rule.as_str()
}

#[test]
fn mimo_twr_the_sizes_are_the_first_versions() {
    assert_eq!(MAX_CONTROLS, 24);
    assert_eq!(MAX_DRIVES, 12);
    assert_eq!(MAX_LIMITS, 8);
    assert_eq!(MAX_RECORD_LEN, 1_048_576);
    assert_eq!(BUILTIN_SAMPLE_CAP, 16_777_216);
    assert_eq!(LAW_FILE_SAMPLE_CAP, 4_194_304);
    assert_eq!(MAX_LAW_VALUES, 8);
    // Each control's reference and response, each limit channel, the drive
    // in force and the drive returned.
    assert_eq!(limits::law_file_frame_samples(24, 8, 12), 80);
    assert_eq!(limits::builtin_samples(4, 1, 2, 4, 1 << 20), 11 << 20);
}

#[test]
fn mimo_twr_a_record_too_long_for_one_call_is_split_in_half_overlapped_segments() {
    // 4 x 4 with no limits: 16 a frame. A 65536-frame record fits one call;
    // a 524288-frame record does not, and the longest power of two that fits
    // is 262144.
    assert_eq!(Segmenting::for_law_file(4, 0, 4, 1 << 16), None);
    let s = Segmenting::for_law_file(4, 0, 4, 1 << 19).unwrap();
    assert_eq!((s.segment_len, s.overlap, s.count), (1 << 18, 1 << 17, 3));
    assert!(s.covers(1 << 19));
    // The largest frame: 80 a frame, 32768-frame segments.
    let s = Segmenting::for_law_file(24, 8, 12, 1 << 20).unwrap();
    assert_eq!((s.segment_len, s.overlap, s.count), (32_768, 16_384, 63));
    assert!(s.covers(1 << 20));
    assert!(80 * s.segment_len <= LAW_FILE_SAMPLE_CAP);
    assert!(80 * 2 * s.segment_len > LAW_FILE_SAMPLE_CAP);
    assert_eq!(s.start(62) + s.segment_len, 1 << 20);
    // One segment of the whole record is the record not split.
    let one = Segmenting {
        segment_len: N,
        overlap: 0,
        count: 1,
    };
    assert!(one.covers(N));
}

/// The largest setup a law file is given, 24 controls by 12 drives with 8
/// limit channels on a 1048576-frame record, split into 32768-frame segments,
/// with the finest model (16384 points, 8193 lines): the model is 52697376
/// bytes and one call 20971520, 73668896 bytes (70.3 MiB) of the 256 MiB cap.
/// With the reference held whole in the setup it was 201326592 bytes more.
#[test]
fn mimo_twr_the_largest_setup_fits_a_law_files_memory() {
    let lines = limits::MAX_GRID_POINTS / 2 + 1;
    let s = Segmenting::for_law_file(24, 8, 12, MAX_RECORD_LEN).unwrap();
    let model = limits::law_file_lowered_bytes(24, 8, 12, lines, 0);
    let total = limits::law_file_lowered_bytes(24, 8, 12, lines, s.segment_len);
    assert_eq!(model, 52_697_376);
    assert_eq!(total - model, 20_971_520);
    assert_eq!(total, 73_668_896);
    assert!(total < limits::LAW_FILE_MEMORY_BYTES / 3, "{total}");
    // The whole reference resident beside it would have been 192 MiB.
    assert_eq!(24 * MAX_RECORD_LEN * 8, 201_326_592);
}

#[test]
fn mimo_twr_a_good_setup_is_accepted() {
    setup().validate().unwrap();
    let mut s = setup();
    s.identification_level_db = None;
    s.validate().unwrap();
    s.segmenting = Some(Segmenting {
        segment_len: 512,
        overlap: 256,
        count: 3,
    });
    s.validate().unwrap();
    assert_eq!((s.call_len(), s.segment_count()), (512, 3));
}

#[test]
fn mimo_twr_every_setup_refusal_is_named() {
    let cases: Vec<(&str, Edit<Setup>)> = vec![
        ("size_out_of_range", Box::new(|s| s.controls = 0)),
        ("size_out_of_range", Box::new(|s| s.drives = 13)),
        ("size_out_of_range", Box::new(|s| s.limits = 9)),
        ("rate_invalid", Box::new(|s| s.fs_hz = 0.0)),
        ("rate_invalid", Box::new(|s| s.fs_hz = f64::NAN)),
        ("record_len_invalid", Box::new(|s| s.record_len = 1000)),
        ("record_len_invalid", Box::new(|s| s.record_len = 1 << 21)),
        ("section_invalid", Box::new(|s| s.section_len = 0)),
        ("section_invalid", Box::new(|s| s.section_start = 900)),
        ("band_invalid", Box::new(|s| s.band_hi_hz = 600.0)),
        ("band_invalid", Box::new(|s| s.band_lo_hz = 400.0)),
        (
            "shape_mismatch",
            Box::new(|s| s.shape = MimoShape::MoreControlsThanDrives),
        ),
        (
            "wrong_length",
            Box::new(|s| {
                s.drive_ceiling_v.pop();
            }),
        ),
        ("value_invalid", Box::new(|s| s.drive_ceiling_v[0] = -1.0)),
        ("model_grid_invalid", Box::new(|s| s.model.grid_df_hz = 0.0)),
        (
            "model_grid_invalid",
            Box::new(|s| s.model.grid_df_hz = 10.0),
        ),
        (
            "wrong_length",
            Box::new(|s| s.model.response = MatrixStack::identity(LINES, 3)),
        ),
        (
            "wrong_length",
            Box::new(|s| s.model.limit_response = MatrixStack::zeros(LINES, 2, 2)),
        ),
        (
            "value_invalid",
            Box::new(|s| s.model.response.set(1, 0, 1, C64::new(f64::NAN, 0.0))),
        ),
        ("wrong_length", Box::new(|s| s.model.coherence.clear())),
        (
            "wrong_length",
            Box::new(|s| s.model.limit_coherence.clear()),
        ),
        ("value_invalid", Box::new(|s| s.model.coherence[3] = 1.5)),
        (
            "wrong_length",
            Box::new(|s| s.model.trusted.truncate(LINES)),
        ),
        (
            "value_invalid",
            Box::new(|s| s.model.coherence_floor = Some(1.5)),
        ),
        ("wrong_length", Box::new(|s| s.model.condition.clear())),
        ("value_invalid", Box::new(|s| s.model.condition[2] = 0.5)),
        (
            "value_invalid",
            Box::new(|s| s.identification_level_db = Some(f64::INFINITY)),
        ),
        ("wrong_length", Box::new(|s| s.weights = vec![1.0])),
        ("value_invalid", Box::new(|s| s.weights[0] = -1.0)),
        ("weights_invalid", Box::new(|s| s.weights = vec![0.0, 0.0])),
        ("wrong_length", Box::new(|s| s.limit_bounds.clear())),
        (
            "value_invalid",
            Box::new(|s| s.limit_bounds[0].peak = Some(0.0)),
        ),
        (
            "value_invalid",
            Box::new(|s| s.limit_bounds[0].rms_window_s = 0.0),
        ),
        (
            "wrong_length",
            Box::new(|s| s.tolerance.gate_pct = vec![10.0]),
        ),
        (
            "tolerance_invalid",
            Box::new(|s| s.tolerance.gate_pct[1] = 0.0),
        ),
        (
            "tolerance_invalid",
            Box::new(|s| s.tolerance.envelope_alarm_frac = 0.6),
        ),
        ("ladder_invalid", Box::new(|s| s.ladder_db.clear())),
        (
            "ladder_invalid",
            Box::new(|s| s.ladder_db = vec![-6.0, -3.0]),
        ),
        (
            "ladder_invalid",
            Box::new(|s| s.ladder_db = vec![-3.0, -6.0, 0.0]),
        ),
        (
            "segmenting_invalid",
            Box::new(|s| {
                s.segmenting = Some(Segmenting {
                    segment_len: 512,
                    overlap: 256,
                    count: 2,
                })
            }),
        ),
        (
            "segmenting_invalid",
            Box::new(|s| {
                s.segmenting = Some(Segmenting {
                    segment_len: 1024,
                    overlap: 256,
                    count: 1,
                })
            }),
        ),
    ];
    for (i, (rule, edit)) in cases.iter().enumerate() {
        let mut s = setup();
        edit(&mut s);
        assert_eq!(refused(&s), *rule, "case {i}");
    }
}

fn verdict(controls: usize) -> PlayVerdict {
    PlayVerdict {
        passed: false,
        global_rms_error_pct: 20.0,
        controls: vec![
            ControlVerdict {
                passed: false,
                rms_error_pct: 20.0,
                peak_error_pct: 30.0,
                spectral_error_db: 1.0,
            };
            controls
        ],
    }
}

#[test]
fn mimo_twr_every_input_refusal_is_named() {
    let s = setup();
    let (resp, lim, drv) = (vec![0.0; 2 * N], vec![0.0; N], vec![0.0; 2 * N]);
    let mut reference = vec![0.0; 2 * N];
    for (i, r) in reference.iter_mut().enumerate() {
        *r = (i as f64 * 0.1).sin();
    }
    let v = verdict(2);
    let play = PlayInputs {
        play_index: 1,
        rung_db: -12.0,
        plays_at_rung: 1,
        kind: PlayKind::Play,
        segment_index: 0,
        reference: &reference,
        response: &resp,
        limits: &lim,
        drive_in_force: &drv,
        limited: false,
        verdict: Some(&v),
    };
    play.check(&s).unwrap();
    let seed = PlayInputs {
        play_index: 0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        response: &[],
        limits: &[],
        drive_in_force: &[],
        verdict: None,
        ..play
    };
    seed.check(&s).unwrap();

    let name = |i: PlayInputs<'_>| i.check(&s).unwrap_err().as_str();
    assert_eq!(
        name(PlayInputs {
            segment_index: 1,
            ..play
        }),
        "segment_out_of_range"
    );
    assert_eq!(
        name(PlayInputs {
            response: &resp[..N],
            ..play
        }),
        "wrong_length"
    );
    assert_eq!(
        name(PlayInputs {
            verdict: None,
            ..play
        }),
        "kind_mismatch"
    );
    assert_eq!(
        name(PlayInputs {
            response: &resp,
            ..seed
        }),
        "kind_mismatch"
    );
    assert_eq!(
        name(PlayInputs {
            reference: &reference[..N],
            ..seed
        }),
        "wrong_length"
    );
    let mut bad = reference.clone();
    bad[7] = f64::NAN;
    assert_eq!(
        name(PlayInputs {
            reference: &bad,
            ..play
        }),
        "non_finite"
    );
    // A segmented call carries the segment's span of every record.
    let mut split = setup();
    split.segmenting = Some(Segmenting {
        segment_len: 512,
        overlap: 256,
        count: 3,
    });
    let span = PlayInputs {
        segment_index: 2,
        reference: &reference[..2 * 512],
        response: &resp[..2 * 512],
        limits: &lim[..512],
        drive_in_force: &drv[..2 * 512],
        ..play
    };
    span.check(&split).unwrap();
    assert_eq!(
        PlayInputs {
            reference: &reference,
            ..span
        }
        .check(&split)
        .unwrap_err()
        .as_str(),
        "wrong_length"
    );
    let short = verdict(1);
    assert_eq!(
        name(PlayInputs {
            verdict: Some(&short),
            ..play
        }),
        "verdict_wrong_count"
    );
}

#[test]
fn mimo_twr_every_answer_refusal_is_named() {
    let s = setup();
    let declared = vec!["gain".to_string(), "step".to_string()];
    let good = || {
        let mut o = PlayOutputs::new(2, N);
        o.values.push(LawValue::new("gain", 1.0));
        o.model_report = Some(vec![ModelChange {
            line: 3,
            relative_change: 0.1,
        }]);
        o
    };
    check_outputs(&good(), &s, &declared).unwrap();

    let cases: Vec<(&str, Edit<PlayOutputs>)> = vec![
        ("wrong_length", Box::new(|o| o.drive.truncate(N + 1))),
        ("wrong_drive_count", Box::new(|o| o.drive.truncate(N))),
        ("non_finite", Box::new(|o| o.drive[5] = f64::INFINITY)),
        ("non_finite", Box::new(|o| o.values[0].value = f64::NAN)),
        (
            "too_many_values",
            Box::new(|o| o.values = vec![LawValue::new("gain", 1.0); 9]),
        ),
        (
            "undeclared_value",
            Box::new(|o| o.values.push(LawValue::new("other", 1.0))),
        ),
        (
            "repeated_value",
            Box::new(|o| o.values.push(LawValue::new("gain", 2.0))),
        ),
        (
            "bad_model_report",
            Box::new(|o| o.model_report.as_mut().unwrap()[0].line = LINES),
        ),
        (
            "bad_model_report",
            Box::new(|o| {
                o.model_report.as_mut().unwrap().push(ModelChange {
                    line: 3,
                    relative_change: 0.2,
                })
            }),
        ),
        (
            "bad_model_report",
            Box::new(|o| o.model_report.as_mut().unwrap()[0].relative_change = -0.1),
        ),
        (
            "non_finite",
            Box::new(|o| o.model_report.as_mut().unwrap()[0].relative_change = f64::NAN),
        ),
    ];
    for (i, (rule, edit)) in cases.iter().enumerate() {
        let mut o = good();
        edit(&mut o);
        assert_eq!(
            check_outputs(&o, &s, &declared).unwrap_err().as_str(),
            *rule,
            "case {i}"
        );
    }
    // A segmented call's drive is the segment's length.
    let mut seg = setup();
    seg.segmenting = Some(Segmenting {
        segment_len: 512,
        overlap: 256,
        count: 3,
    });
    check_outputs(&PlayOutputs::new(2, 512), &seg, &declared).unwrap();
    assert_eq!(
        check_outputs(&PlayOutputs::new(2, N), &seg, &declared).unwrap_err(),
        OutputRule::WrongDriveCount
    );
    assert_eq!(
        check_outputs(&PlayOutputs::new(2, 500), &seg, &declared).unwrap_err(),
        OutputRule::WrongLength
    );
    let mut o = good();
    o.reset();
    assert_eq!(o, PlayOutputs::new(2, N));
}

#[test]
fn mimo_twr_a_wrong_drive_count_is_refused_by_its_own_name() {
    let s = setup();
    // Whole records of the call's length, one short and one over the drives.
    for records in [1, 3] {
        let o = PlayOutputs::new(records, N);
        assert_eq!(
            check_outputs(&o, &s, &[]).unwrap_err(),
            OutputRule::WrongDriveCount,
            "{records} records"
        );
    }
    // Not whole records: still the wrong length. No drive at all is too.
    let mut o = PlayOutputs::new(2, N);
    o.drive.pop();
    assert_eq!(
        check_outputs(&o, &s, &[]).unwrap_err(),
        OutputRule::WrongLength
    );
    o.drive.clear();
    assert_eq!(
        check_outputs(&o, &s, &[]).unwrap_err(),
        OutputRule::WrongLength
    );
    let r = OutputRule::WrongDriveCount;
    assert_eq!(r.as_str(), "wrong_drive_count");
    assert_eq!(
        serde_json::to_value(r).unwrap(),
        serde_json::json!("wrong_drive_count")
    );
    assert_eq!(LawFault::BadOutput(r).reason(), "wrong_drive_count");
}

#[test]
fn mimo_twr_the_fault_and_rule_names_are_stable() {
    assert_eq!(LawFault::Failed("x".into()).reason(), "error");
    assert_eq!(LawFault::Crashed("x".into()).reason(), "panicked");
    assert_eq!(
        LawFault::OverBudget {
            took_s: 2.0,
            budget_s: 1.0
        }
        .reason(),
        "over_budget"
    );
    assert_eq!(LawFault::OverMemory.reason(), "over_memory");
    assert_eq!(
        LawFault::BadOutput(OutputRule::OverCeiling).reason(),
        "over_ceiling"
    );
    for (r, n) in [
        (OutputRule::PeakRise, "peak_rise"),
        (OutputRule::BinRise, "bin_rise"),
        (OutputRule::FirstDrive, "first_drive"),
    ] {
        assert_eq!(r.as_str(), n);
        assert_eq!(serde_json::to_value(r).unwrap(), serde_json::json!(n));
    }
    assert_eq!(PlayKind::Repeat.as_str(), "repeat");
    assert_eq!(
        BUILTIN_LAW_IDS,
        ["matrix", "gradient", "paired", "followed", "tempered"]
    );
    assert_eq!(DEFAULT_LAW_ID, BUILTIN_LAW_IDS[0]);
}

fn manifest() -> LawManifest {
    LawManifest {
        shapes: vec![MimoShape::Square, MimoShape::MoreControlsThanDrives],
        changes_model: false,
        max_record_len: 1 << 20,
        segmented: true,
        values: vec!["gain".into()],
    }
}

#[test]
fn mimo_twr_every_law_refusal_is_named() {
    let s = setup();
    check_law_accepts(&manifest(), &s, LawKind::Builtin).unwrap();
    check_law_accepts(&manifest(), &s, LawKind::LawFile).unwrap();
    let name =
        |m: &LawManifest, s: &Setup, k| check_law_accepts(m, s, k).unwrap_err().rule.as_str();

    let mut m = manifest();
    m.shapes.clear();
    assert_eq!(name(&m, &s, LawKind::Builtin), "manifest_invalid");
    let mut m = manifest();
    m.shapes.push(MimoShape::Square);
    assert_eq!(name(&m, &s, LawKind::Builtin), "manifest_invalid");
    let mut m = manifest();
    m.values.push("gain".into());
    assert_eq!(name(&m, &s, LawKind::Builtin), "manifest_invalid");
    let mut m = manifest();
    m.max_record_len = 0;
    assert_eq!(name(&m, &s, LawKind::Builtin), "manifest_invalid");

    let mut m = manifest();
    m.shapes = vec![MimoShape::FewerControlsThanDrives];
    assert_eq!(name(&m, &s, LawKind::Builtin), "law_shape_not_accepted");
    let mut m = manifest();
    m.max_record_len = 512;
    assert_eq!(name(&m, &s, LawKind::Builtin), "law_record_too_long");

    let mut split = setup();
    split.segmenting = Some(Segmenting {
        segment_len: 512,
        overlap: 256,
        count: 3,
    });
    let mut m = manifest();
    m.segmented = false;
    assert_eq!(
        name(&m, &split, LawKind::LawFile),
        "law_segmenting_not_accepted"
    );
    // A whole record a law file cannot carry in one call: 24 controls, 12
    // drives, 8 limits over 131072 frames.
    let mut big = setup();
    big.record_len = 1 << 17;
    big.controls = 24;
    big.drives = 12;
    big.limits = 8;
    assert_eq!(
        name(&manifest(), &big, LawKind::LawFile),
        "law_file_over_cap"
    );
    check_law_accepts(&manifest(), &big, LawKind::Builtin).unwrap();
}

fn reference_set() -> ReferenceSet {
    let col = |name: &str| ReferenceColumn {
        name: name.into(),
        units: "g".into(),
        samples: (0..64)
            .map(|n| {
                if n == 0 || n == 63 {
                    0.0
                } else {
                    (n as f64).sin()
                }
            })
            .collect(),
    };
    ReferenceSet {
        sha256: "ab".repeat(32),
        fs_hz: 1024.0,
        frames: 64,
        columns: vec![col("front"), col("rear")],
    }
}

#[test]
fn mimo_twr_every_reference_set_refusal_is_named() {
    reference_set().validate().unwrap();
    assert_eq!(reference_set().column("rear").unwrap().units, "g");
    let cases: Vec<(&str, Option<&str>, Edit<ReferenceSet>)> = vec![
        (
            "sha256_invalid",
            None,
            Box::new(|r| r.sha256 = "AB".repeat(32)),
        ),
        (
            "sha256_invalid",
            None,
            Box::new(|r| {
                r.sha256.pop();
            }),
        ),
        ("rate_invalid", None, Box::new(|r| r.fs_hz = -1.0)),
        ("length_invalid", None, Box::new(|r| r.frames = 1)),
        (
            "length_invalid",
            None,
            Box::new(|r| r.frames = (1 << 20) + 1),
        ),
        ("columns_invalid", None, Box::new(|r| r.columns.clear())),
        (
            "columns_invalid",
            Some(""),
            Box::new(|r| r.columns[0].name.clear()),
        ),
        (
            "columns_invalid",
            Some("front"),
            Box::new(|r| r.columns[0].units.clear()),
        ),
        (
            "columns_invalid",
            Some("front"),
            Box::new(|r| r.columns[1].name = "front".into()),
        ),
        (
            "wrong_length",
            Some("rear"),
            Box::new(|r| r.columns[1].samples.truncate(10)),
        ),
        (
            "non_finite",
            Some("front"),
            Box::new(|r| r.columns[0].samples[5] = f64::NAN),
        ),
        (
            "ends_not_at_rest",
            Some("rear"),
            Box::new(|r| r.columns[1].samples[63] = 0.5),
        ),
        (
            "ends_not_at_rest",
            Some("front"),
            Box::new(|r| r.columns[0].samples[0] = -0.5),
        ),
    ];
    for (i, (rule, column, edit)) in cases.iter().enumerate() {
        let mut r = reference_set();
        edit(&mut r);
        let e = r.validate().unwrap_err();
        assert_eq!(e.rule.as_str(), *rule, "case {i}");
        assert_eq!(e.column.as_deref(), *column, "case {i}");
    }
    // An all-zero column is at rest.
    let mut r = reference_set();
    r.columns[0].samples.fill(0.0);
    r.validate().unwrap();
}

struct Silent;

impl MimoTwrLawFactory for Silent {
    fn build(&self, _setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Err(LawFault::Failed("not used".into()))
    }
    fn describe(&self) -> LawDescriptor {
        LawDescriptor {
            id: "matrix".into(),
            name: "matrix".into(),
            version: "0".into(),
            sha256: None,
            params: serde_json::json!({}),
        }
    }
    fn manifest(&self) -> LawManifest {
        manifest()
    }
    fn kind(&self) -> LawKind {
        LawKind::Builtin
    }
}

fn config() -> MimoTwrConfig {
    MimoTwrConfig {
        title: String::new(),
        fs_hz: 1024.0,
        channels: vec![],
        reference: ReferenceSelection {
            sha256: "ab".repeat(32),
            columns: vec![],
        },
        conditioning: Conditioning {
            remove_mean: true,
            highpass_hz: None,
            fix_ends: true,
            lead_in_s: 0.5,
            lead_out_s: 0.5,
        },
        identification: IdentificationSettings {
            grid_points: None,
            coherence_floor: 0.8,
            level_db: -20.0,
            max_drive_vrms: 1.0,
            level_rule: crate::limits::DEFAULT_LEVEL_RULE,
        },
        prediction: PredictionSettings {
            judge_reachable: false,
            peak_velocity: None,
            displacement_pkpk: None,
        },
        ladder: LadderSettings {
            rungs_db: crate::limits::DEFAULT_LADDER_DB.to_vec(),
            mode: LadderMode::Auto,
            max_plays_per_rung: 8,
            repeats: Repeats::Once,
            correct_between_repeats: false,
            end_on_repeat_miss: false,
            rung_rule: crate::limits::DEFAULT_RUNG_RULE,
        },
        law: LawChoice {
            id: "matrix".into(),
            params: serde_json::json!({}),
        },
        tolerances: Tolerances::default(),
        limits: DriveLimits {
            max_peak_rise_db: 10.0,
            max_line_rise_db: 10.0,
            first_drive_ratio: 1.0,
            divergence_plays: 3,
            law_misses: 3,
            unseen_share_alarm_pct: Some(crate::limits::DEFAULT_UNSEEN_SHARE_ALARM_PCT),
            unseen_share_stop_pct: Some(crate::limits::DEFAULT_UNSEEN_SHARE_STOP_PCT),
            unseen_peak_alarm_pct: Some(crate::limits::DEFAULT_UNSEEN_PEAK_ALARM_PCT),
            unseen_peak_stop_pct: Some(crate::limits::DEFAULT_UNSEEN_PEAK_STOP_PCT),
        },
        band_hz: None,
    }
}

fn no_whole_call(
    _: &mut dyn MimoTwrLaw,
    _: &Setup,
    _: &[String],
    _: &PlayInputs<'_>,
) -> Result<(Vec<f64>, Vec<PlayOutputs>), (usize, LawFault)> {
    Err((0, LawFault::Failed("not used".into())))
}

#[test]
fn mimo_twr_the_engine_refuses_a_setup_it_cannot_run_by_name() {
    let mut c = config();
    c.reference.sha256 = reference_set().sha256;
    let e = match MimoTwrEngine::new(
        c,
        std::sync::Arc::new(reference_set()),
        std::sync::Arc::new(Silent),
        no_whole_call,
    ) {
        Err(e) => e,
        Ok(_) => panic!("a setup with no channels was taken"),
    };
    assert_eq!(e.reason(), "config_invalid");
    assert!(e.to_string().contains("0 controls"), "{e}");
}

#[test]
fn mimo_twr_the_engine_types_have_their_wire_names() {
    use serde_json::json;
    assert_eq!(serde_json::to_value(RunState::Held).unwrap(), json!("held"));
    assert_eq!(
        serde_json::to_value(Phase::PredictionHold).unwrap(),
        json!("prediction_hold")
    );
    assert_eq!(
        serde_json::to_value(HoldAnswer {
            channel: "a1".into(),
            choice: HoldChoice::WidenTolerance { gate_pct: 15.0 },
        })
        .unwrap(),
        json!({"channel": "a1", "choice": "widen_tolerance", "gate_pct": 15.0})
    );
    assert_eq!(
        serde_json::to_value(Repeats::Count { count: 3 }).unwrap(),
        json!({"kind": "count", "count": 3})
    );
    assert_eq!(ChannelRole::Limit.as_str(), "limit");
    assert_eq!(TripKind::LimitRms.as_str(), "limit_rms");
    assert_eq!(
        serde_json::to_value(TripKind::DriveVpk).unwrap(),
        json!("drive_vpk")
    );
    assert_eq!(
        serde_json::to_value(Outcome::LawFault).unwrap(),
        json!("law_fault")
    );
    let round = serde_json::to_string(&config()).unwrap();
    assert_eq!(
        serde_json::from_str::<MimoTwrConfig>(&round).unwrap(),
        config()
    );
}

/// The split has one source, the law math's plan: the largest setup (24
/// controls, 12 drives, 8 limits, 1048576 frames) under the cap of 4194304 on
/// (2 x controls + limits + 2 x drives) x segment frames gives the law math's
/// 32768-frame plan, and the setup's split is that plan as stated.
#[test]
fn mimo_twr_the_largest_setup_is_split_by_the_law_maths_plan() {
    use hertzforge_mimo_twr_law_math::segment::SegmentPlan;
    let weight = 2 * MAX_CONTROLS + MAX_LIMITS + 2 * MAX_DRIVES;
    assert_eq!(weight, 80);
    let plan = Segmenting::law_file_plan(MAX_CONTROLS, MAX_LIMITS, MAX_DRIVES, MAX_RECORD_LEN)
        .expect("a plan");
    assert_eq!(
        plan,
        SegmentPlan::for_cap(MAX_RECORD_LEN, weight, LAW_FILE_SAMPLE_CAP).unwrap()
    );
    assert_eq!(
        (plan.segment_len, plan.count(), plan.hop()),
        (32_768, 63, 16_384)
    );
    let s = Segmenting::for_law_file(MAX_CONTROLS, MAX_LIMITS, MAX_DRIVES, MAX_RECORD_LEN).unwrap();
    assert_eq!(Segmenting::from_plan(&plan), Some(s));
    assert_eq!((s.segment_len, s.overlap, s.count), (32_768, 16_384, 63));
    for i in 0..s.count {
        assert_eq!(s.start(i), plan.start(i));
    }
    assert!(s.covers(MAX_RECORD_LEN));
    // A record that fits one call is the plan of one segment, which the setup
    // states as no split.
    let one = Segmenting::law_file_plan(4, 0, 4, 1 << 16).unwrap();
    assert_eq!(one.count(), 1);
    assert_eq!(Segmenting::from_plan(&one), None);
}

/// The split the setup states through the law math's plan is the split the
/// contracts computed on their own, on every size and record length a setup
/// accepts.
#[test]
fn mimo_twr_the_split_is_unchanged_on_every_accepted_size() {
    fn own(controls: usize, limits: usize, drives: usize, n: usize) -> Option<Segmenting> {
        let per_frame = limits::law_file_frame_samples(controls, limits, drives).max(1);
        if per_frame.saturating_mul(n) <= LAW_FILE_SAMPLE_CAP {
            return None;
        }
        let most = LAW_FILE_SAMPLE_CAP / per_frame;
        if most < 2 {
            return None;
        }
        let segment_len = 1usize << (usize::BITS - 1 - most.leading_zeros());
        Some(Segmenting {
            segment_len,
            overlap: segment_len / 2,
            count: 2 * n / segment_len - 1,
        })
    }
    let mut split = 0;
    for c in 0..=MAX_CONTROLS {
        for l in 0..=MAX_LIMITS {
            for d in 0..=MAX_DRIVES {
                for k in 1..=MAX_RECORD_LEN.trailing_zeros() {
                    let n = 1usize << k;
                    let s = Segmenting::for_law_file(c, l, d, n);
                    assert_eq!(s, own(c, l, d, n), "{c} {l} {d} {n}");
                    split += usize::from(s.is_some());
                }
            }
        }
    }
    assert!(split > 0);
}

/// A setup's split shares half a segment with each neighbour, the only
/// overlap the law math plays: segments that tile the record with any other
/// overlap are refused as `segmenting_invalid`, naming the overlap.
#[test]
fn mimo_twr_a_split_other_than_half_overlapped_is_refused() {
    for (segment_len, overlap, count) in [(256, 0, 4), (512, 384, 5), (256, 64, 5)] {
        let split = Segmenting {
            segment_len,
            overlap,
            count,
        };
        assert_eq!(
            split.start(count - 1) + segment_len,
            N,
            "it tiles the record"
        );
        assert!(!split.covers(N), "{split:?}");
        let mut s = setup();
        s.segmenting = Some(split);
        assert_eq!(refused(&s), "segmenting_invalid", "{split:?}");
        let e = s.validate().unwrap_err();
        assert!(e.message.contains("half"), "{}", e.message);
    }
    let mut s = setup();
    s.segmenting = Some(Segmenting {
        segment_len: 512,
        overlap: 256,
        count: 3,
    });
    assert!(s.validate().is_ok());
}

#[test]
fn mimo_twr_the_owners_defaults_are_the_first_rung_level_and_leaving_a_settled_rung() {
    assert_eq!(crate::limits::DEFAULT_LEVEL_RULE, LevelRule::FirstRungDrive);
    assert_eq!(crate::limits::DEFAULT_RUNG_RULE, RungRule::WhenSettled);
    // A setup that names neither rule takes them; both others stay named.
    let mut v = serde_json::to_value(config()).unwrap();
    v["identification"]
        .as_object_mut()
        .unwrap()
        .remove("level_rule");
    v["ladder"].as_object_mut().unwrap().remove("rung_rule");
    let c: MimoTwrConfig = serde_json::from_value(v).unwrap();
    assert_eq!(c.identification.level_rule, LevelRule::FirstRungDrive);
    assert_eq!(c.ladder.rung_rule, RungRule::WhenSettled);
    let mut v = serde_json::to_value(config()).unwrap();
    v["identification"]["level_rule"] = "under_reference".into();
    v["ladder"]["rung_rule"] = "on_pass".into();
    let c: MimoTwrConfig = serde_json::from_value(v).unwrap();
    assert_eq!(c.identification.level_rule, LevelRule::UnderReference);
    assert_eq!(c.ladder.rung_rule, RungRule::OnPass);
}

/// A reachable target 6.75 times its reference's peak gives the envelope
/// of the reference's own peak, not more: asserted against the peak
/// itself, so any factor over 1 fails it.
#[test]
fn mimo_twr_a_reachable_target_never_widens_the_envelope_past_its_reference() {
    use crate::run::envelope_peak;
    let reference: Vec<f64> = (0..64).map(|k| (k as f64 * 0.3).sin()).collect();
    let wide: Vec<f64> = reference.iter().map(|v| 6.75 * v).collect();
    let narrow: Vec<f64> = reference.iter().map(|v| 0.5 * v).collect();
    let m = reference.iter().sum::<f64>() / reference.len() as f64;
    let own = reference.iter().fold(0.0f64, |a, v| a.max((v - m).abs()));
    assert!(own > 0.9, "{own}");
    assert_eq!(envelope_peak(&reference, &reference), own);
    assert_eq!(envelope_peak(&wide, &reference), own);
    assert_eq!(envelope_peak(&narrow, &reference), 0.5 * own);
}

#[test]
fn mimo_twr_a_lower_rung_is_left_only_on_a_plateau_and_growth_ends_the_run() {
    use crate::run::{rung_step, RungStep};
    let ws = RungRule::WhenSettled;
    let step = |w: &[f64], last: bool| rung_step(ws, w, false, false, last);
    // The reviewer's case: 24.4 % then 55.5 % at -9 dB is growth, not a
    // plateau.
    assert!(
        matches!(step(&[24.4, 55.5], false), RungStep::Diverged { error, .. } if error == 55.5)
    );
    // Two rises in a row, each under the factor, end the run too.
    assert!(matches!(
        step(&[10.0, 11.0, 12.5], false),
        RungStep::Diverged { .. }
    ));
    // One play is not a plateau; two within 5 % are.
    assert_eq!(step(&[10.0], false), RungStep::Stay);
    assert_eq!(step(&[10.0, 10.3], false), RungStep::Leave);
    assert_eq!(step(&[10.0, 9.7], false), RungStep::Leave);
    // Still improving by more than 5 % a play: stay, and at the last
    // allowed play leave if the last is the best.
    assert_eq!(step(&[10.0, 8.0], false), RungStep::Stay);
    assert_eq!(step(&[10.0, 8.0], true), RungStep::Leave);
    // One bad play then a recovery: no end.
    assert_eq!(step(&[10.0, 12.0], false), RungStep::Stay);
    assert_eq!(step(&[10.0, 12.0, 10.2], false), RungStep::Leave);
    // A guard on the last play holds the rung; OnPass leaves on a pass only.
    assert_eq!(
        rung_step(ws, &[10.0, 10.1], false, true, false),
        RungStep::Stay
    );
    assert_eq!(
        rung_step(RungRule::OnPass, &[10.0, 10.1], false, false, false),
        RungStep::Stay
    );
    assert_eq!(
        rung_step(RungRule::OnPass, &[10.0, 10.1], true, false, false),
        RungStep::Leave
    );
    assert_eq!(
        rung_step(RungRule::OnPass, &[10.0, 9.0], false, false, true),
        RungStep::Spent
    );
}

/// The step up's ceiling check, through the check the ladder calls before
/// it leaves a rung (`leave_check`, from `after_play` on the rule's step
/// and so before the operator's jump up), with the rung's errors inside
/// their bound: a drive carried up over a ceiling is refused, naming the
/// drive. Through the engine it cannot be reached, since every drive the
/// law gives is refused over its ceiling at full level before it is in
/// force; this is the check behind that one.
#[test]
fn mimo_twr_a_step_up_is_refused_when_the_drive_carried_up_is_over_a_ceiling() {
    use crate::run::{leave_check, LeaveRefused};
    let n = 8;
    let within = [5.0, 5.0];
    let gates = [10.0, 10.0];
    let mut d = vec![0.5; 2 * n];
    assert_eq!(
        leave_check(&within, &gates, &d, n, &[1.0, 1.0], -6.0),
        Ok(())
    );
    // Over the ceiling at full level, though under it at the next rung.
    d[n + 3] = 1.5;
    match leave_check(&within, &gates, &d, n, &[1.0, 1.0], -6.0) {
        Err(LeaveRefused::Ceiling(e)) => assert!(e.contains("drive 1"), "{e}"),
        other => panic!("a drive over its ceiling was carried up: {other:?}"),
    }
    // A non-finite sample is over every ceiling.
    d[n + 3] = f64::NAN;
    assert!(matches!(
        leave_check(&within, &gates, &d, n, &[1.0, 1.0], -12.0),
        Err(LeaveRefused::Ceiling(_))
    ));
}

#[test]
fn mimo_twr_a_drive_sample_that_is_not_finite_is_over_every_ceiling() {
    use crate::run::checked_peak;
    assert_eq!(checked_peak(&[0.5, -2.0, 1.0]), 2.0);
    assert_eq!(checked_peak(&[0.5, f64::NAN, 1.0]), f64::INFINITY);
    assert_eq!(checked_peak(&[f64::NEG_INFINITY]), f64::INFINITY);
}

/// A station path that records whether anything was fired, and every watch
/// budget asked of it: at the arm, and each fired watch's.
struct Recorded {
    fired: std::sync::Arc<std::sync::atomic::AtomicBool>,
    budgets: std::sync::Arc<std::sync::Mutex<Vec<std::time::Duration>>>,
}

impl crate::shot::ShotPath for Recorded {
    fn arm(&mut self, fs_hz: f64) -> Result<crate::shot::StationFacts, String> {
        Ok(crate::shot::StationFacts {
            fs_hz,
            block_frames: 128,
            cover_frames: Some(4096),
            derived_lag_frames: 0,
        })
    }
    fn set_quiet_frames(&mut self, _frames: usize) {}
    fn watch_budget(&self, requested: std::time::Duration) -> Result<std::time::Duration, String> {
        self.budgets.lock().unwrap().push(requested);
        Ok(requested)
    }
    fn fire(
        &mut self,
        _drive: &[f64],
        _n_drive: usize,
        _cancel: Option<&std::sync::atomic::AtomicBool>,
        watch: hertzforge_shock_host::service::firer::InputWatch,
    ) -> Result<hertzforge_shock_host::service::firer::WatchedShot, String> {
        self.budgets.lock().unwrap().push(watch.budget());
        self.fired.store(true, std::sync::atomic::Ordering::SeqCst);
        Err("the test station plays nothing".into())
    }
    fn stop(&mut self) -> Result<(), String> {
        Ok(())
    }
    fn emergency_stop(&mut self) -> Result<(), String> {
        Ok(())
    }
}

/// A setup of two controls and two drives, each drive's ceiling 1 V, and
/// its reference.
fn config_2x2() -> (MimoTwrConfig, ReferenceSet) {
    let mut c = config();
    let reference = reference_set();
    c.reference.sha256 = reference.sha256.clone();
    let use_ = |id: &str, role: ChannelRole, ceiling: Option<f64>| ChannelUse {
        channel: id.into(),
        role,
        weight: None,
        gate_pct: None,
        ceiling_vpk: ceiling,
        limit: None,
    };
    c.channels = vec![
        use_("0", ChannelRole::Control, None),
        use_("1", ChannelRole::Control, None),
        use_("2", ChannelRole::Drive, Some(1.0)),
        use_("3", ChannelRole::Drive, Some(1.0)),
    ];
    c.reference.columns = vec![
        ColumnAssignment {
            column: "front".into(),
            channel: Some("0".into()),
        },
        ColumnAssignment {
            column: "rear".into(),
            channel: Some("1".into()),
        },
    ];
    (c, reference)
}

/// An engine of two controls and two drives, each drive's ceiling 1 V,
/// armed on a station path that records whether it fired.
fn armed_on_record() -> (MimoTwrEngine, std::sync::Arc<std::sync::atomic::AtomicBool>) {
    let (e, fired, _) = armed_on_record_with(None);
    (e, fired)
}

type Budgets = std::sync::Arc<std::sync::Mutex<Vec<std::time::Duration>>>;

/// [`armed_on_record`] with `budget` set before the arm, and the watch
/// budgets the station path was asked for.
fn armed_on_record_with(
    budget: Option<std::time::Duration>,
) -> (
    MimoTwrEngine,
    std::sync::Arc<std::sync::atomic::AtomicBool>,
    Budgets,
) {
    let (mut e, t) = two_by_two();
    if let Some(b) = budget {
        e.set_watch_budget(b).unwrap();
    }
    let fired = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let budgets = Budgets::default();
    e.arm_with(
        Box::new(Recorded {
            fired: std::sync::Arc::clone(&fired),
            budgets: std::sync::Arc::clone(&budgets),
        }),
        &t,
    )
    .unwrap();
    (e, fired, budgets)
}

/// The engine of [`armed_on_record`], not yet armed, and its table.
fn two_by_two() -> (MimoTwrEngine, hertzforge_channel_table::ChannelTable) {
    use hertzforge_channel_table::{Channel, ChannelRole as TableRole, ChannelTable};
    let (c, reference) = config_2x2();
    let e = MimoTwrEngine::new(
        c,
        std::sync::Arc::new(reference),
        std::sync::Arc::new(Silent),
        no_whole_call,
    )
    .unwrap();
    let mut t = ChannelTable::new();
    for (i, role) in [
        TableRole::Control,
        TableRole::Control,
        TableRole::Drive,
        TableRole::Drive,
    ]
    .into_iter()
    .enumerate()
    {
        let mut ch = Channel::new(i as u32);
        ch.role = role;
        t.channels.push(ch);
    }
    (e, t)
}

/// The watch budget set before the arm is the one the arm checks against the
/// station and the one every play's watch asks for; with none set, both are
/// the default 100 ms.
#[test]
fn mimo_twr_the_watch_budget_set_before_the_arm_is_what_every_play_s_watch_asks_for() {
    use hertzforge_shock_host::service::firer::DEFAULT_WATCH_BUDGET;
    use std::time::Duration;
    let len = 256;
    for (set, asked) in [
        (None, DEFAULT_WATCH_BUDGET),
        (Some(Duration::from_secs(1)), Duration::from_secs(1)),
    ] {
        let (mut e, _, budgets) = armed_on_record_with(set);
        for _ in 0..2 {
            let plan = e.watch_plan(None);
            let _ = e.fire(&vec![0.25; 2 * len], len, plan);
        }
        // The arm's check, then each of two plays: its station's budget and
        // its watch's.
        assert_eq!(*budgets.lock().unwrap(), vec![asked; 5], "{set:?}");
    }
}

/// A watch budget is for the simulator, whose time does not pass while the
/// host is busy: a run given one is refused at its arm on a hardware station,
/// by name, and arms on the simulator.
#[test]
fn mimo_twr_a_watch_budget_is_refused_at_the_arm_on_a_hardware_station() {
    use hertzforge_module_abi::StationClass;
    use std::time::Duration;
    for class in [StationClass::NiSimulated, StationClass::NiReal] {
        let (mut e, t) = two_by_two();
        e.set_watch_budget(Duration::from_secs(1)).unwrap();
        let backend = hertzforge_hal_sim::SimConfig::new().build();
        let err = e.arm(Box::new(backend), t, class).unwrap_err();
        assert!(
            err.to_string()
                .contains("a watch budget other than the default is for the simulator only"),
            "{class:?}: {err}"
        );
        assert_eq!(e.state().0, RunState::Configured, "{class:?}");
    }
    let (mut e, t) = two_by_two();
    e.set_watch_budget(Duration::from_secs(1)).unwrap();
    let backend = hertzforge_hal_sim::SimConfig::new()
        .min_lookahead_frames(4096)
        .build();
    e.arm(Box::new(backend), t, StationClass::HertzforgeSim)
        .unwrap();
    assert_eq!(e.state().0, RunState::Armed);
}

/// The budget is set before the arm, and not after it.
#[test]
fn mimo_twr_a_watch_budget_after_the_arm_is_refused() {
    let (mut e, _, _) = armed_on_record_with(None);
    assert!(e
        .set_watch_budget(std::time::Duration::from_secs(1))
        .is_err());
}

#[test]
fn mimo_twr_a_drive_over_its_ceiling_or_not_finite_never_reaches_the_station() {
    let len = 256;
    for (bad, what) in [(1.5, "over"), (f64::NAN, "not finite")] {
        let (mut e, fired) = armed_on_record();
        let mut drive = vec![0.25; 2 * len];
        drive[len + 7] = bad;
        let plan = e.watch_plan(None);
        let t = e.fire(&drive, len, plan).unwrap_err();
        assert_eq!(t.kind, TripKind::DriveVpk, "{what}");
        assert_eq!(t.channel.as_deref(), Some("3"), "{what}");
        assert!(!fired.load(std::sync::atomic::Ordering::SeqCst), "{what}");
        // Under the ceiling, the drive is fired.
        let (mut e, fired) = armed_on_record();
        let plan = e.watch_plan(None);
        let _ = e.fire(&vec![0.25; 2 * len], len, plan);
        assert!(fired.load(std::sync::atomic::Ordering::SeqCst));
    }
}

/// Measurement noise on a flat error can rise two plays in a row; a rise
/// counts toward the rises that end a run only when it is over the plateau
/// fraction, 5 % play over play. A flat error with noise-sized wobble (each
/// rise 2 to 6 %, never two over 5 % in a row) is never ended as diverged
/// on any play: under the plateau rule its second play is a plateau, and
/// under the pass rule it plays on to its last allowed play.
#[test]
fn mimo_twr_a_flat_error_with_noise_sized_wobble_is_a_plateau_not_divergence() {
    use crate::run::{rung_step, RungStep};
    let wobble = [10.0, 10.3, 10.6, 10.4, 10.7, 10.95, 10.5, 10.8];
    for rule in [RungRule::WhenSettled, RungRule::OnPass] {
        for k in 1..=wobble.len() {
            let last = k == wobble.len();
            let got = rung_step(rule, &wobble[..k], false, false, last);
            assert!(
                !matches!(got, RungStep::Diverged { .. }),
                "{rule:?}, play {k}: {got:?}"
            );
            match rule {
                // The engine leaves on the first plateau, the second play.
                RungRule::WhenSettled if k == 2 => assert_eq!(got, RungStep::Leave),
                RungRule::OnPass if last => assert_eq!(got, RungStep::Spent),
                RungRule::OnPass => assert_eq!(got, RungStep::Stay, "play {k}"),
                _ => {}
            }
        }
    }
    // A rise over the fraction still counts: two of them in a row end it.
    assert!(matches!(
        rung_step(RungRule::OnPass, &[10.0, 10.6, 11.2], false, false, false),
        RungStep::Diverged { .. }
    ));
}

/// Divergence is judged inside a rung only: a rung's first play sets that
/// rung's best and is not compared with the rung before, so a first play 3
/// times the rung before's best does not end the run by itself (on a
/// structure that changes with level, runs that complete often step up so).
/// The factor and the rises then act within the new rung.
#[test]
fn mimo_twr_a_rungs_first_play_is_not_compared_with_the_rung_before() {
    use crate::run::{rung_step, RungStep};
    for rule in [RungRule::WhenSettled, RungRule::OnPass] {
        let step = |w: &[f64]| rung_step(rule, w, false, false, false);
        // The rung before's best was 10 %: a first play at 30 % goes on.
        assert_eq!(step(&[30.0]), RungStep::Stay, "{rule:?}");
        // Within the rung, over 1.5 times its own best ends the run.
        assert_eq!(
            step(&[30.0, 46.0]),
            RungStep::Diverged {
                error: 46.0,
                bound: 45.0
            },
            "{rule:?}"
        );
        // Two rises in a row within the rung, each over 5 %, end it.
        assert!(
            matches!(step(&[30.0, 32.0, 34.0]), RungStep::Diverged { .. }),
            "{rule:?}"
        );
    }
}

/// A widened control's bands grow at each frame by the absolute value of
/// its unreachable part (its reference less its reachable reference), taken
/// about that part's mean as every envelope is.
#[test]
fn mimo_twr_a_widened_controls_bands_grow_by_its_unreachable_part_about_the_mean() {
    use crate::run::unreachable_widening;
    let reference = [1.0, -2.0, 3.0, 0.5];
    let reachable = [0.5, -1.0, 1.0, 0.5];
    // Unreachable part 0.5, -1.0, 2.0, 0.0; its mean 0.375.
    let w = unreachable_widening(&reference, &reachable);
    let want = [0.125, 1.375, 1.625, 0.375];
    for (g, x) in w.iter().zip(want) {
        assert!((g - x).abs() < 1e-12, "{w:?}");
    }
    // A reachable reference that is the reference: no growth.
    assert!(unreachable_widening(&reference, &reference)
        .iter()
        .all(|v| *v == 0.0));
}

/// The envelope is the one guard on a law whose error grows only at rung
/// changes, so a setup may not set it out of the way: an abort band over
/// [`MAX_ENVELOPE_ABORT_FRAC`] of the reference's peak is refused by name,
/// as is an alarm band over the abort band (single-output TWR's rule) and a
/// band that is not a number above 0. The widest accepted is 1.0 for both.
#[test]
fn mimo_twr_an_envelope_band_over_its_widest_or_an_alarm_over_the_abort_is_refused_by_name() {
    use crate::limits::MAX_ENVELOPE_ABORT_FRAC;
    assert_eq!(MAX_ENVELOPE_ABORT_FRAC, 1.0);
    let built = |alarm: f64, abort: f64| {
        let (mut c, reference) = config_2x2();
        c.tolerances.envelope_alarm_frac = alarm;
        c.tolerances.envelope_abort_frac = abort;
        MimoTwrEngine::new(
            c,
            std::sync::Arc::new(reference),
            std::sync::Arc::new(Silent),
            no_whole_call,
        )
        .map(|_| ())
    };
    assert!(built(1.0, 1.0).is_ok());
    assert!(built(0.25, 0.5).is_ok());
    for (alarm, abort, says) in [
        (0.5, 1.0001, "abort fraction"),
        (50.0, 100.0, "abort fraction"),
        (0.25, f64::INFINITY, "abort fraction"),
        (0.6, 0.5, "alarm fraction"),
        (0.25, f64::NAN, "abort fraction"),
        (0.0, 0.5, "alarm fraction"),
    ] {
        let e = built(alarm, abort).unwrap_err();
        assert_eq!(e.reason(), "config_invalid", "{alarm} {abort}");
        assert!(e.to_string().contains(says), "{alarm} {abort}: {e}");
    }
}

/// The envelope's count of points allowed out is the second way to set it
/// aside once the abort band is capped, so a count over
/// [`MAX_ENVELOPE_POINTS_OUT`] is refused by name. The default is 1; 64 is
/// the most accepted.
#[test]
fn mimo_twr_an_envelope_count_of_points_out_over_its_most_is_refused_by_name() {
    use crate::limits::MAX_ENVELOPE_POINTS_OUT;
    assert_eq!(MAX_ENVELOPE_POINTS_OUT, 64);
    let built = |points: u32| {
        let (mut c, reference) = config_2x2();
        c.tolerances.envelope_points_out = points;
        MimoTwrEngine::new(
            c,
            std::sync::Arc::new(reference),
            std::sync::Arc::new(Silent),
            no_whole_call,
        )
        .map(|_| ())
    };
    for ok in [1, 16, MAX_ENVELOPE_POINTS_OUT] {
        assert!(built(ok).is_ok(), "{ok}");
    }
    for bad in [MAX_ENVELOPE_POINTS_OUT + 1, 1000, u32::MAX] {
        let e = built(bad).unwrap_err();
        assert_eq!(e.reason(), "config_invalid", "{bad}");
        assert!(e.to_string().contains("points allowed out"), "{bad}: {e}");
    }
}

/// A rung below full level is left only when every control's error on its
/// best play is at most [`RUNG_LEAVE_MAX_TOLERANCES`] times its own gate
/// (50 % at the default 10 %), a value that is not a number counting as
/// over; the bound is first, the drive's ceiling check after it.
#[test]
fn mimo_twr_a_rung_is_left_only_from_a_best_play_within_five_tolerances() {
    use crate::limits::RUNG_LEAVE_MAX_TOLERANCES;
    use crate::run::{leave_check, LeaveRefused};
    assert_eq!(RUNG_LEAVE_MAX_TOLERANCES, 5.0);
    let n = 8;
    let d = vec![0.5; 2 * n];
    let ok = |e: &[f64], g: &[f64]| leave_check(e, g, &d, n, &[1.0, 1.0], -6.0);
    assert_eq!(ok(&[12.0, 50.0], &[10.0, 10.0]), Ok(()));
    assert_eq!(
        ok(&[12.0, 50.1], &[10.0, 10.0]),
        Err(LeaveRefused::OverBound {
            control: 1,
            error: 50.1,
            bound: 50.0
        })
    );
    // Each control against its own gate: a widened gate of 99 % leaves at
    // 89 %, while 55 % on a control at 10 % does not.
    assert_eq!(ok(&[89.0, 20.0], &[99.0, 10.0]), Ok(()));
    assert!(matches!(
        ok(&[89.0, 55.0], &[99.0, 10.0]),
        Err(LeaveRefused::OverBound { control: 1, .. })
    ));
    assert!(matches!(
        ok(&[f64::NAN, 5.0], &[10.0, 10.0]),
        Err(LeaveRefused::OverBound { control: 0, .. })
    ));
    // Over the bound and over a ceiling: the bound is named.
    let mut hot = d.clone();
    hot[3] = 1.5;
    assert!(matches!(
        leave_check(&[60.0, 5.0], &[10.0, 10.0], &hot, n, &[1.0, 1.0], -6.0),
        Err(LeaveRefused::OverBound { .. })
    ));
}

/// The first-drive bound reads the model as the law reads it: interpolated
/// in magnitude and unwrapped phase between grid lines, not the nearest
/// grid line. A tone halfway between a grid line of gain 1 and one of gain
/// 3 is predicted at gain 2.
#[test]
fn mimo_twr_the_first_drive_bound_reads_the_model_interpolated_as_the_law_does() {
    use crate::run::first_drive_ratios;
    // 8 Hz, 16 frames: record lines every 0.5 Hz; the grid every 1 Hz.
    let (fs, n) = (8.0, 16usize);
    let gains = [1.0, 1.0, 3.0, 3.0, 3.0];
    let h = MatrixStack::from_vec(
        gains.len(),
        1,
        1,
        gains.iter().map(|g| C64::new(*g, 0.0)).collect(),
    )
    .unwrap();
    let tone = |a: f64| -> Vec<f64> {
        (0..n)
            .map(|t| a * (std::f64::consts::TAU * 1.5 * t as f64 / fs).cos())
            .collect()
    };
    let r = first_drive_ratios(1.0, &h, fs, &tone(1.0), &tone(2.0));
    assert_eq!(r.len(), 1);
    // The nearest grid line (2 Hz, gain 3) would read 1.5.
    assert!((r[0] - 1.0).abs() < 1e-9, "{r:?}");
}

/// A tripped play's end detail says the sample that tripped and the play's
/// worst excursion against the band; a trip with no worst reads as before.
#[test]
fn mimo_twr_an_envelope_end_says_the_first_sample_over_and_the_worst() {
    use crate::run::trip_detail;
    let mut t = Trip {
        kind: TripKind::Envelope,
        channel: Some("3".into()),
        value: 0.6,
        bound: 0.5,
        at_frame: Some(501),
        worst: None,
    };
    assert_eq!(trip_detail(&t), "envelope on channel 3: 0.6 against 0.5");
    t.worst = Some(Excursion {
        channel: "4".into(),
        value: 1.5,
        bound: 0.5,
        at_frame: 530,
    });
    assert_eq!(
        trip_detail(&t),
        "envelope on channel 3: 0.6 against 0.5 at frame 501; the play's worst: 1.5 \
         against 0.5 (3.00 times the band) on channel 4 at frame 530"
    );
}

/// The 2 x 2 setup's model on the default grid (1024 points at 1024 Hz,
/// 1 Hz): each drive moves its own control alone, every line trusted, and
/// the matrix zero, which gives no inverse, on the grid lines of `zero`
/// (none when `None`).
fn model_zero_on(zero: Option<std::ops::RangeInclusive<usize>>) -> crate::setup::Model {
    let lines = 513;
    let mut response = MatrixStack::identity(lines, 2);
    for k in zero.into_iter().flatten() {
        for i in 0..2 {
            response.set(k, i, i, C64::new(0.0, 0.0));
        }
    }
    crate::setup::Model {
        grid_df_hz: 1.0,
        response,
        limit_response: MatrixStack::zeros(lines, 0, 2),
        coherence: vec![1.0; 2 * lines],
        limit_coherence: vec![],
        trusted: vec![true; 2 * lines],
        coherence_floor: None,
        condition: vec![1.0; lines],
    }
}

/// A record line whose model gives no inverse is taken as untrusted for
/// every control: the prediction's note counts it, its reference content
/// is in each control's untrusted share, and it holds the run when it takes
/// the share over the gate. The 2 x 2 setup's reference is a tone near
/// 163 Hz: a hole in the model over it holds the run; a hole far from it
/// is counted and does not.
#[test]
fn mimo_twr_a_line_with_no_inverse_is_counted_in_the_untrusted_share_and_can_hold_the_run() {
    let record_lines_in = |e: &MimoTwrEngine, lo: f64, hi: f64| {
        let r = e.record();
        let df = r.fs_hz / r.record_len as f64;
        (0..=r.record_len / 2)
            .map(|k| k as f64 * df)
            .filter(|f| *f >= lo && *f <= hi && *f >= r.band_hz[0] && *f <= r.band_hz[1])
            .count()
    };

    // No hole: nothing dropped, nothing untrusted, not held.
    let (mut e, _) = armed_on_record();
    let p = e
        .take_model(model_zero_on(None), &[1.0, 1.0])
        .unwrap()
        .clone();
    assert!(!p.held);
    for c in &p.controls {
        assert!(c.not_judged_pct < 1e-9, "{c:?}");
        assert!(c.note.is_none(), "{c:?}");
    }
    assert_eq!(e.state().1, Phase::AwaitingReview);

    // A hole far from the tone: counted, a small share, not held.
    let (mut e, _) = armed_on_record();
    let far = record_lines_in(&e, 350.0, 360.0);
    assert!(far > 0);
    let p = e
        .take_model(model_zero_on(Some(350..=360)), &[1.0, 1.0])
        .unwrap()
        .clone();
    assert!(!p.held, "{p:?}");
    for c in &p.controls {
        let note = c.note.as_deref().unwrap_or("");
        assert!(
            note.contains(&format!(
                "{far} record lines of the band give the model no inverse and are taken as \
                 untrusted"
            )),
            "{note}"
        );
        assert!(
            c.not_judged_pct > 0.0 && c.not_judged_pct < c.gate_pct,
            "{c:?}"
        );
        assert!(!c.held);
    }
    assert_eq!(e.state(), (RunState::Review, Phase::AwaitingReview));

    // A hole over the tone: most of each reference is on the dropped lines,
    // so the untrusted share is over the gate and the run is held.
    let (mut e, _) = armed_on_record();
    let over = record_lines_in(&e, 120.0, 210.0);
    let p = e
        .take_model(model_zero_on(Some(120..=210)), &[1.0, 1.0])
        .unwrap()
        .clone();
    assert!(p.held, "{p:?}");
    for c in &p.controls {
        let note = c.note.as_deref().unwrap_or("");
        assert!(
            note.contains(&format!(
                "{over} record lines of the band give the model no inverse"
            )),
            "{note}"
        );
        assert!(c.not_judged_pct > c.gate_pct, "{c:?}");
        assert!(c.held, "{c:?}");
        assert!(note.contains("over its 10 % gate"), "{note}");
    }
    assert_eq!(e.state(), (RunState::Held, Phase::PredictionHold));
}

fn unseen_limits(
    share_alarm: Option<f64>,
    share_stop: Option<f64>,
    peak_alarm: Option<f64>,
    peak_stop: Option<f64>,
) -> DriveLimits {
    DriveLimits {
        max_peak_rise_db: 10.0,
        max_line_rise_db: 10.0,
        first_drive_ratio: 1.0,
        divergence_plays: 3,
        law_misses: 3,
        unseen_share_alarm_pct: share_alarm,
        unseen_share_stop_pct: share_stop,
        unseen_peak_alarm_pct: peak_alarm,
        unseen_peak_stop_pct: peak_stop,
    }
}

fn unseen_reading(share_pct: f64, peak_pct: [f64; 2]) -> UnseenDrive {
    UnseenDrive {
        share_pct,
        peak_v: peak_pct.iter().map(|p| p / 10.0).collect(),
        peak_pct: peak_pct.to_vec(),
    }
}

#[test]
fn mimo_twr_an_unseen_drive_limit_is_reached_at_its_value_not_only_over_it() {
    use crate::run::judge_unseen;
    let drives = vec!["d1".to_string(), "d2".to_string()];
    let lim = unseen_limits(Some(5.0), Some(20.0), Some(10.0), Some(25.0));
    // Each alarm at its value exactly: raised, and recorded by kind.
    let (stop, alarms) = judge_unseen(&lim, &drives, Some(&unseen_reading(5.0, [1.0, 10.0])));
    assert_eq!(stop, None);
    let kinds: Vec<_> = alarms.iter().map(|t| (t.kind, t.channel.clone())).collect();
    assert_eq!(
        kinds,
        vec![
            (TripKind::UnseenShare, None),
            (TripKind::UnseenPeak, Some("d2".to_string()))
        ]
    );
    // Just under both alarms: nothing.
    let (stop, alarms) = judge_unseen(&lim, &drives, Some(&unseen_reading(4.999, [9.999, 1.0])));
    assert_eq!((stop, alarms.len()), (None, 0));
    // The share stop at its value exactly.
    let (stop, alarms) = judge_unseen(&lim, &drives, Some(&unseen_reading(20.0, [1.0, 1.0])));
    let t = stop.expect("the share stop at its value");
    assert_eq!(
        (t.kind, t.value, t.bound),
        (TripKind::UnseenShare, 20.0, 20.0)
    );
    assert!(alarms.is_empty());
    // The peak stop at its value exactly, naming the drive.
    let (stop, _) = judge_unseen(&lim, &drives, Some(&unseen_reading(1.0, [25.0, 2.0])));
    let t = stop.expect("the peak stop at its value");
    assert_eq!(
        (t.kind, t.channel.as_deref(), t.value),
        (TripKind::UnseenPeak, Some("d1"), 25.0)
    );
    // Stops at 100: a share of the whole reaches the share's.
    let hundred = unseen_limits(None, Some(100.0), None, Some(100.0));
    let (stop, _) = judge_unseen(&hundred, &drives, Some(&unseen_reading(100.0, [1.0, 1.0])));
    assert_eq!(stop.map(|t| t.kind), Some(TripKind::UnseenShare));
}

#[test]
fn mimo_twr_an_unseen_drive_reading_that_is_not_a_number_or_cannot_be_made_reaches_any_stop() {
    use crate::run::judge_unseen;
    let drives = vec!["d1".to_string(), "d2".to_string()];
    let nan_share = unseen_reading(f64::NAN, [1.0, 1.0]);
    let nan_peak = unseen_reading(1.0, [1.0, f64::NAN]);
    for (share_stop, peak_stop, want) in [
        (Some(20.0), Some(25.0), Some(TripKind::UnseenShare)),
        (Some(100.0), None, Some(TripKind::UnseenShare)),
        (None, Some(25.0), Some(TripKind::UnseenPeak)),
        (None, Some(100.0), Some(TripKind::UnseenPeak)),
        (None, None, None),
    ] {
        let lim = unseen_limits(None, share_stop, None, peak_stop);
        for u in [Some(&nan_share), Some(&nan_peak), None] {
            let (stop, alarms) = judge_unseen(&lim, &drives, u);
            assert_eq!(
                stop.as_ref().map(|t| t.kind),
                want,
                "{share_stop:?} {peak_stop:?} {u:?}"
            );
            if let Some(t) = stop {
                assert_eq!(t.value, 100.0, "{t:?}");
            }
            assert!(alarms.is_empty());
        }
    }
}

#[test]
fn mimo_twr_an_unseen_drive_stop_at_100_or_off_is_not_stated() {
    let on = unseen_limits(None, Some(99.9), None, Some(99.9));
    assert!(on.unseen_guard_stated());
    assert!(on.unseen_stops_off().is_empty());
    for (share, peak, off) in [
        (Some(100.0), Some(25.0), vec!["unseen_share_stop_pct"]),
        (Some(20.0), Some(100.0), vec!["unseen_peak_stop_pct"]),
        (
            Some(150.0),
            None,
            vec!["unseen_share_stop_pct", "unseen_peak_stop_pct"],
        ),
        (
            None,
            Some(f64::NAN),
            vec!["unseen_share_stop_pct", "unseen_peak_stop_pct"],
        ),
    ] {
        let l = unseen_limits(None, share, None, peak);
        assert!(!l.unseen_guard_stated(), "{share:?} {peak:?}");
        assert_eq!(l.unseen_stops_off(), off);
    }
}

/// On a square setup the engine reads, and so judges, drive outside the band
/// alone. The 2 x 2 setup with a model in which both controls see only the
/// drives' sum on every line (rank one): the drives in opposition on a line
/// of the band are drive the model says no control sees, which a split of
/// the band reads as all unseen; the engine does not read it, so no stop or
/// alarm, at limits far under it. A steady offset on a drive is outside the
/// band and is read and stopped.
#[test]
fn mimo_twr_a_square_setup_judges_drive_outside_the_band_and_not_a_rank_deficient_band() {
    use crate::judge::{projection, unseen_drive};
    use crate::run::judge_unseen;
    let lines = 513;
    let mut response = MatrixStack::zeros(lines, 2, 2);
    for k in 0..lines {
        for r in 0..2 {
            for c in 0..2 {
                response.set(k, r, c, C64::new(1.0, 0.0));
            }
        }
    }
    let model = crate::setup::Model {
        grid_df_hz: 1.0,
        response,
        limit_response: MatrixStack::zeros(lines, 0, 2),
        coherence: vec![1.0; 2 * lines],
        limit_coherence: vec![],
        trusted: vec![true; 2 * lines],
        coherence_floor: None,
        condition: vec![f64::INFINITY; lines],
    };
    let (mut e, fired) = armed_on_record();
    assert!(!e.judges_in_band());
    let _ = e.take_model(model.clone(), &[1.0, 1.0]);
    let r = e.record();
    let (n, fs) = (r.record_len, r.fs_hz);
    let mid = 0.5 * (r.band_hz[0] + r.band_hz[1]);
    let k = (mid * n as f64 / fs).round();
    let tone: Vec<f64> = (0..n)
        .map(|t| 0.5 * (std::f64::consts::TAU * k * t as f64 / n as f64).cos())
        .collect();
    let opposed: Vec<f64> = tone
        .iter()
        .copied()
        .chain(tone.iter().map(|v| -v))
        .collect();
    let band = (r.band_hz[0], r.band_hz[1]);
    // Split in the band, the model calls all of it unseen.
    let split = unseen_drive(
        &opposed,
        2,
        projection(&model).as_ref(),
        true,
        1.0,
        fs,
        band,
        &[1.0, 1.0],
    )
    .expect("a reading");
    assert!(split.share_pct > 99.0, "{split:?}");
    // The engine on the square setup: nothing in band is read or judged.
    let tight = unseen_limits(Some(1e-6), Some(1e-6), Some(1e-6), Some(1e-6));
    let drives = vec!["2".to_string(), "3".to_string()];
    let u = e.read_unseen(&opposed).expect("a reading");
    assert!(u.share_pct < 1e-12 && u.worst_peak().0 < 1e-9, "{u:?}");
    let (stop, alarms) = judge_unseen(&tight, &drives, Some(&u));
    assert_eq!((stop, alarms.len()), (None, 0), "{u:?}");
    // A steady 0.3 V on the first drive: outside the band, read whole and
    // stopped at the defaults on its peak, 30 % of the 1 V ceiling.
    let mut offset = opposed.clone();
    for v in offset[..n].iter_mut() {
        *v += 0.3;
    }
    let u = e.read_unseen(&offset).expect("a reading");
    assert!((u.peak_v[0] - 0.3).abs() < 1e-9, "{u:?}");
    let defaults = unseen_limits(Some(5.0), Some(20.0), Some(10.0), Some(25.0));
    let (stop, _) = judge_unseen(&defaults, &drives, Some(&u));
    let t = stop.expect("stopped");
    assert_eq!(
        (t.kind, t.channel.as_deref()),
        (TripKind::UnseenPeak, Some("2"))
    );
    assert!(!fired.load(std::sync::atomic::Ordering::SeqCst));
}
