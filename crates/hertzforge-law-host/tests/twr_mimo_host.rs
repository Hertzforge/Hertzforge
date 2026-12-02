//! The law host's `twr-mimo` world: a MIMO TWR law file loads by its world,
//! is built for a setup it accepts and refused one it does not, runs its seed
//! and iterate under the host's budget, memory cap and trap handling, and has
//! every malformed answer refused by name. A law file of another world is not
//! a MIMO TWR law.

use hertzforge_law_host::twr_mimo::{
    check_twr_mimo_accepts, drive_over_ceiling, twr_shape_of, Complex, ControlVerdict, LimitBound,
    MatrixStack, MimoTwrInputs, MimoTwrSetup, Model, PlayKind, PlayVerdict, Segmenting,
    TwrTolerance,
};
use hertzforge_law_host::{
    HostConfig, LawError, LawHost, Param, ParamValue, TwrMimoOutputRule, TWR_MIMO_WORLD,
};
use std::path::PathBuf;
use std::time::Duration;

fn law_bytes(name: &str) -> Vec<u8> {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().expect("the test binary knows its own path");
    for dir in exe.ancestors().skip(1) {
        let p: PathBuf = dir.join("wasm32-wasip2").join("release").join(&file);
        if p.is_file() {
            return std::fs::read(&p).unwrap();
        }
    }
    panic!("the law file {file} is not built. Run `bash scripts/build_laws.sh`.");
}

const MINIMAL: &str = "law_fixture_twr_mimo_minimal";
const MISBEHAVE: &str = "law_fixture_twr_mimo_misbehave";
const PAIRED: &str = "hertzforge_law_twr_mimo_paired";
const SHOCK_MIMO: &str = "law_fixture_shock_mimo_minimal";

const BUDGET: Duration = Duration::from_secs(5);

fn host() -> LawHost {
    LawHost::new(HostConfig::default()).unwrap()
}

fn not_a_law(e: LawError) -> String {
    match e {
        LawError::NotALaw(why) => why,
        other => panic!("expected NotALaw, got {other:?}"),
    }
}

fn c(re: f64) -> Complex {
    Complex { re, im: 0.0 }
}

/// A setup of `controls x drives` and one limit channel over `record_len`
/// frames at 1024 Hz, a diagonal model on 9 grid lines, split into
/// `segment_len` segments when one is given.
fn setup(controls: u32, drives: u32, record_len: u32, segment_len: Option<u32>) -> MimoTwrSetup {
    let lines = 9u32;
    let mut data = Vec::new();
    for _ in 0..lines {
        for i in 0..controls {
            for j in 0..drives {
                data.push(c(if i == j { 1.0 } else { 0.1 }));
            }
        }
    }
    let n = (controls * lines) as usize;
    MimoTwrSetup {
        controls,
        drives,
        limits: 1,
        fs_hz: 1024.0,
        record_len,
        section_start: 0,
        section_len: record_len,
        shape: twr_shape_of(controls as usize, drives as usize),
        band_lo_hz: 10.0,
        band_hi_hz: 500.0,
        drive_ceiling_v: vec![2.0; drives as usize],
        model: Model {
            grid_df_hz: 64.0,
            lines,
            response: MatrixStack {
                lines,
                rows: controls,
                cols: drives,
                data,
            },
            limit_response: MatrixStack {
                lines,
                rows: 1,
                cols: drives,
                data: vec![c(0.5); (lines * drives) as usize],
            },
            coherence: vec![1.0; n],
            limit_coherence: vec![1.0; lines as usize],
            trusted: vec![true; n],
            coherence_floor: 0.8,
            condition: vec![1.0; lines as usize],
        },
        identification_level_db: -20.0,
        weights: vec![1.0; controls as usize],
        limit_bounds: vec![LimitBound {
            peak: Some(5.0),
            running_rms: None,
            rms_window_s: 0.1,
        }],
        tolerance: TwrTolerance {
            gate_pct: vec![10.0; controls as usize],
            envelope_alarm_frac: 0.2,
            envelope_abort_frac: 0.4,
        },
        ladder_db: vec![-6.0, -3.0, 0.0],
        segmenting: segment_len.map(|l| Segmenting {
            segment_len: l,
            overlap: l / 2,
            count: 2 * record_len / l - 1,
        }),
    }
}

fn call_len(s: &MimoTwrSetup) -> usize {
    s.segmenting
        .map(|g| g.segment_len as usize)
        .unwrap_or(s.record_len as usize)
}

fn seed_inputs(s: &MimoTwrSetup, segment: u32) -> MimoTwrInputs {
    let len = call_len(s);
    MimoTwrInputs {
        play_index: 0,
        rung_db: -6.0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        segment_index: segment,
        reference: vec![0.5; s.controls as usize * len],
        response: Vec::new(),
        limits: Vec::new(),
        drive_in_force: Vec::new(),
        limited: false,
        verdict: None,
    }
}

fn play_inputs(s: &MimoTwrSetup, segment: u32) -> MimoTwrInputs {
    let len = call_len(s);
    let verdict = ControlVerdict {
        passed: false,
        rms_error_pct: 20.0,
        peak_error_pct: 20.0,
        spectral_error_db: 1.0,
    };
    MimoTwrInputs {
        play_index: 1,
        rung_db: -6.0,
        plays_at_rung: 1,
        kind: PlayKind::Play,
        segment_index: segment,
        reference: vec![0.5; s.controls as usize * len],
        response: vec![0.4; s.controls as usize * len],
        limits: vec![0.1; s.limits as usize * len],
        drive_in_force: vec![0.2; s.drives as usize * len],
        limited: false,
        verdict: Some(PlayVerdict {
            passed: false,
            global_rms_error_pct: 20.0,
            controls: vec![verdict; s.controls as usize],
        }),
    }
}

fn mode(m: &str) -> Vec<Param> {
    vec![Param {
        key: "mode".into(),
        value: ParamValue::Choice(m.into()),
    }]
}

#[test]
fn mimo_twr_the_world_is_named() {
    assert_eq!(TWR_MIMO_WORLD, "twr-mimo");
}

#[test]
fn mimo_twr_a_law_file_loads_with_its_manifest() {
    let law = host().load_twr_mimo(&law_bytes(MINIMAL)).unwrap();
    let m = law.manifest();
    assert_eq!(m.law.name, "silence");
    assert_eq!(m.shapes.len(), 3);
    assert!(m.segmented && !m.changes_model);
    assert_eq!(m.max_record_len, 1 << 20);
    assert_eq!(law.identity().sha256.len(), 64);
}

#[test]
fn mimo_twr_load_any_loads_the_world() {
    let l = host().load_any(&law_bytes(MINIMAL)).unwrap();
    assert_eq!(l.world(), "twr-mimo");
    assert_eq!(l.identity().name, "silence");
}

#[test]
fn mimo_twr_a_law_file_of_another_world_is_not_a_mimo_twr_law() {
    let h = host();
    let why = match h.load_twr_mimo(&law_bytes(SHOCK_MIMO)) {
        Err(e) => not_a_law(e),
        Ok(_) => panic!("a MIMO Shock law file loaded as a MIMO TWR law"),
    };
    assert!(why.starts_with("not a MIMO TWR law"), "{why}");
    // The other loaders are unchanged: the MIMO Shock file still loads as one.
    assert_eq!(
        h.load_any(&law_bytes(SHOCK_MIMO)).unwrap().world(),
        "shock-mimo"
    );
}

#[test]
fn mimo_twr_bytes_that_are_not_a_component_fail_to_compile() {
    assert!(matches!(
        host().load_twr_mimo(b"not wasm"),
        Err(LawError::Compile(_))
    ));
}

#[test]
fn mimo_twr_a_law_file_runs_its_seed_and_iterate() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let s = setup(2, 2, 64, None);
    let mut i = law.instantiate(&s, &mode("ok"), BUDGET).unwrap();
    let built = i.memory_bytes();
    assert!(built > 0 && built <= HostConfig::default().memory_limit_bytes);
    let seed = i.seed(&seed_inputs(&s, 0), BUDGET).unwrap();
    assert_eq!(seed.drive, vec![0.2; 2 * 64]);
    assert!(i.memory_bytes() >= built, "a memory only grows");
    let next = i.iterate(&play_inputs(&s, 0), BUDGET).unwrap();
    assert_eq!(next.drive, vec![0.2; 2 * 64]);
    assert_eq!(next.values[0].key, "calls");
    // The kinds are checked: a seed is not an iterate.
    assert!(matches!(
        i.iterate(&seed_inputs(&s, 0), BUDGET),
        Err(LawError::InputsInvalid(_))
    ));
    assert!(matches!(
        i.seed(&play_inputs(&s, 0), BUDGET),
        Err(LawError::InputsInvalid(_))
    ));
    let mut short = play_inputs(&s, 0);
    short.reference.pop();
    assert!(matches!(
        i.iterate(&short, BUDGET),
        Err(LawError::InputsInvalid(_))
    ));
}

#[test]
fn mimo_twr_each_malformed_answer_is_refused_by_name() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let s = setup(3, 2, 64, None);
    let cases = [
        ("wrong_drive_count", TwrMimoOutputRule::WrongDriveCount),
        ("wrong_length", TwrMimoOutputRule::WrongLength),
        ("nan", TwrMimoOutputRule::NonFinite),
        ("infinite_value", TwrMimoOutputRule::NonFinite),
        ("too_many_values", TwrMimoOutputRule::TooManyValues),
        ("undeclared", TwrMimoOutputRule::UndeclaredValue),
        ("repeated", TwrMimoOutputRule::RepeatedValue),
        ("model_line_off_grid", TwrMimoOutputRule::BadModelReport),
        ("model_line_twice", TwrMimoOutputRule::BadModelReport),
        ("model_negative_change", TwrMimoOutputRule::BadModelReport),
    ];
    for (m, want) in cases {
        let mut i = law.instantiate(&s, &mode(m), BUDGET).unwrap();
        i.seed(&seed_inputs(&s, 0), BUDGET).unwrap();
        match i.iterate(&play_inputs(&s, 0), BUDGET) {
            Err(LawError::BadTwrMimoOutput { rule, detail }) => {
                assert_eq!(rule, want, "{m}: {detail}");
                println!("{m}: {} ({detail})", rule.as_str());
            }
            other => panic!("{m}: expected {}, got {other:?}", want.as_str()),
        }
        // A refused answer does not poison the instance.
        assert!(!i.is_poisoned(), "{m}");
    }
}

#[test]
fn mimo_twr_a_drive_over_its_ceiling_is_named_for_the_controller() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let s = setup(2, 2, 64, None);
    let mut i = law.instantiate(&s, &mode("over_ceiling"), BUDGET).unwrap();
    let seed = i.seed(&seed_inputs(&s, 0), BUDGET).unwrap();
    assert_eq!(drive_over_ceiling(&seed, &s), None);
    let out = i.iterate(&play_inputs(&s, 0), BUDGET).unwrap();
    let x = drive_over_ceiling(&out, &s).expect("the drive over its ceiling is named");
    assert_eq!(x.drive, 1);
    assert_eq!(x.peak_v, 4.0);
    assert_eq!(x.ceiling_v, 2.0);
    assert!(x.to_string().contains("over_ceiling"), "{x}");
}

#[test]
fn mimo_twr_a_trap_a_late_call_and_memory_past_the_cap_poison_the_instance() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let s = setup(2, 2, 64, None);
    for (m, budget) in [
        ("trap", BUDGET),
        ("spin", Duration::from_millis(50)),
        ("grow", BUDGET),
    ] {
        let mut i = law.instantiate(&s, &mode(m), BUDGET).unwrap();
        i.seed(&seed_inputs(&s, 0), BUDGET).unwrap();
        let e = i.iterate(&play_inputs(&s, 0), budget).unwrap_err();
        match (m, &e) {
            ("trap", LawError::Trap(why)) => assert!(why.contains("on purpose"), "{why}"),
            ("spin", LawError::Deadline { budget: b }) => assert_eq!(*b, budget),
            ("grow", LawError::Memory { .. }) => {}
            _ => panic!("{m}: {e:?}"),
        }
        assert!(i.is_poisoned(), "{m}");
        assert!(matches!(
            i.iterate(&play_inputs(&s, 0), BUDGET),
            Err(LawError::Poisoned(_))
        ));
    }
    let mut i = law.instantiate(&s, &mode("seed_trap"), BUDGET).unwrap();
    assert!(matches!(
        i.seed(&seed_inputs(&s, 0), BUDGET),
        Err(LawError::Trap(_))
    ));
    assert!(i.is_poisoned());
}

#[test]
fn mimo_twr_a_law_error_and_a_refused_run_are_the_laws_own() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let s = setup(2, 2, 64, None);
    match law.instantiate(&s, &mode("new_error"), BUDGET) {
        Err(LawError::Law(why)) => assert!(why.contains("on purpose"), "{why}"),
        Err(e) => panic!("{e:?}"),
        Ok(_) => panic!("the run was not refused"),
    }
    let mut i = law.instantiate(&s, &mode("law_error"), BUDGET).unwrap();
    i.seed(&seed_inputs(&s, 0), BUDGET).unwrap();
    assert!(matches!(
        i.iterate(&play_inputs(&s, 0), BUDGET),
        Err(LawError::Law(_))
    ));
    assert!(!i.is_poisoned());
}

#[test]
fn mimo_twr_state_kept_wrongly_between_segments_is_refused_on_the_segment() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let s = setup(2, 2, 256, Some(64));
    let mut i = law.instantiate(&s, &mode("segment_state"), BUDGET).unwrap();
    for seg in 0..7 {
        i.seed(&seed_inputs(&s, seg), BUDGET).unwrap();
    }
    i.iterate(&play_inputs(&s, 0), BUDGET).unwrap();
    match i.iterate(&play_inputs(&s, 1), BUDGET) {
        Err(LawError::BadTwrMimoOutput { rule, detail }) => {
            assert_eq!(rule, TwrMimoOutputRule::WrongDriveCount, "{detail}");
            assert!(detail.contains("4 drive records"), "{detail}");
        }
        other => panic!("{other:?}"),
    }
    // A segment index past the split is the caller's error.
    assert!(matches!(
        i.iterate(&play_inputs(&s, 7), BUDGET),
        Err(LawError::InputsInvalid(_))
    ));
}

#[test]
fn mimo_twr_the_paired_law_file_refuses_a_wide_setup_by_its_manifest() {
    let law = host().load_twr_mimo(&law_bytes(PAIRED)).unwrap();
    assert_eq!(law.manifest().law.name, "paired");
    let wide = setup(2, 3, 64, None);
    let why = match law.instantiate(&wide, &[], BUDGET) {
        Err(LawError::SetupInvalid(why)) => why,
        Err(e) => panic!("{e:?}"),
        Ok(_) => panic!("a wide setup was built"),
    };
    assert!(
        why.contains("square and more_controls_than_drives, not fewer_controls_than_drives"),
        "{why}"
    );
    assert!(check_twr_mimo_accepts(law.manifest(), &setup(3, 2, 64, None)).is_ok());
    let s = setup(2, 2, 64, None);
    let mut i = law.instantiate(&s, &[], BUDGET).unwrap();
    let out = i.seed(&seed_inputs(&s, 0), BUDGET).unwrap();
    assert_eq!(out.drive.len(), 2 * 64);
    // the four counts the built-ins report, dropped_lines the last
    let keys: Vec<&str> = out.values.iter().map(|v| v.key.as_str()).collect();
    assert_eq!(
        keys,
        [
            "corrected_lines",
            "clamped_lines",
            "peak_scale",
            "dropped_lines"
        ]
    );
}

#[test]
fn mimo_twr_a_setup_that_does_not_hold_together_is_refused() {
    let law = host().load_twr_mimo(&law_bytes(MISBEHAVE)).unwrap();
    let mut s = setup(2, 2, 64, None);
    s.model.trusted.pop();
    assert!(matches!(
        law.instantiate(&s, &mode("ok"), BUDGET),
        Err(LawError::SetupInvalid(_))
    ));
    let mut s = setup(2, 2, 256, Some(64));
    s.segmenting.as_mut().unwrap().overlap = 0;
    match law.instantiate(&s, &mode("ok"), BUDGET) {
        Err(LawError::SetupInvalid(why)) => assert!(why.contains("half"), "{why}"),
        Err(e) => panic!("{e:?}"),
        Ok(_) => panic!("a split without half overlap was built"),
    }
    // The coherence floor is between 0 and 1, or not a number when unstated.
    let mut s = setup(2, 2, 64, None);
    s.model.coherence_floor = 1.5;
    match law.instantiate(&s, &mode("ok"), BUDGET) {
        Err(LawError::SetupInvalid(why)) => assert!(why.contains("coherence floor"), "{why}"),
        Err(e) => panic!("{e:?}"),
        Ok(_) => panic!("a coherence floor of 1.5 was accepted"),
    }
    let mut s = setup(2, 2, 64, None);
    s.model.coherence_floor = f64::NAN;
    assert!(law.instantiate(&s, &mode("ok"), BUDGET).is_ok());
}
