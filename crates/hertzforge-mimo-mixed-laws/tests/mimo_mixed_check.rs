//! The MIMO Mixed check: the built-in pair passes each of the nine required
//! cases, each on the simulator's existing structure its own facts name, and
//! the whole check's record clears the built-in in each role; a tone law
//! that misses its level and a floor law that overdrives fail. A check run
//! times its laws' calls on the clocks it is handed.

use hertzforge_hal_sim::plants::SineStructure;
use hertzforge_hal_sim::SimConfig;
use hertzforge_mimo_mixed::service::MimoMixedLaws;
use hertzforge_mimo_mixed_laws::{
    mimo_mixed_check_config, mimo_mixed_check_record, mimo_mixed_check_station, role_record_clears,
    run_mimo_mixed_check_case, run_mimo_mixed_check_case_with, LawRole, MimoMixedCheckCase,
    MimoMixedCheckClocks, CHECK_UNHURRIED,
};
use hertzforge_mimo_sine::law::{
    LawDescriptor, LawManifest, LawSetup, LawValues, MimoSineLaw, MimoSineLawFactory,
};
use hertzforge_mimo_sine::tick::{LawFault, TickInputs, TickOutputs};
use hertzforge_random_laws::CheckStatus;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

/// A clock that stands still, as the simulator's time does while a law
/// computes: a test's verdict then does not rest on how busy the machine is.
struct StoppedClock;

impl hertzforge_random::LawClock for StoppedClock {
    fn now_s(&self) -> f64 {
        0.0
    }
}

impl hertzforge_sine::law::LawClock for StoppedClock {
    fn now_s(&self) -> f64 {
        0.0
    }
}

fn stopped() -> MimoMixedCheckClocks {
    MimoMixedCheckClocks {
        floor: Arc::new(StoppedClock),
        tones: Arc::new(StoppedClock),
    }
}

/// A tone clock read 1 s late once, at the end of the first tone call (t1's
/// engage): what a loaded machine did to a check run on the wall clock.
struct LateAtFirstEngage(AtomicUsize);

impl hertzforge_sine::law::LawClock for LateAtFirstEngage {
    fn now_s(&self) -> f64 {
        if self.0.fetch_add(1, Ordering::SeqCst) == 0 {
            0.0
        } else {
            1.0
        }
    }
}

fn station(case: MimoMixedCheckCase) -> Box<dyn hertzforge_hal::Backend> {
    let st = mimo_mixed_check_station(case);
    let s = SineStructure::from_name(st.structure).expect("an existing structure");
    let (n_out, n_d) = s.dims();
    assert_eq!(
        (n_out, s.n_controls(), n_d),
        (st.n_outputs, st.n_controls, st.n_drives),
        "{}",
        st.structure
    );
    Box::new(
        SimConfig::new()
            .sample_rate_hz(st.fs_hz)
            .plant(s.build().model)
            .noise_level(st.noise_rms_g)
            .transport_delay_samples(st.transport_delay_samples)
            .seed(st.seed)
            .shared_clock(true)
            .build(),
    )
}

fn builtin(case: MimoMixedCheckCase) -> MimoMixedLaws {
    MimoMixedLaws::builtin(&mimo_mixed_check_config(case)).expect("built-in laws")
}

/// Run `case` with the built-in pair and print its verdict.
fn built_in_case(case: MimoMixedCheckCase) -> bool {
    let t = std::time::Instant::now();
    let r = run_mimo_mixed_check_case(case, &builtin(case), station(case)).expect("run");
    eprintln!(
        "{} {} ({:.0} s): {}",
        if r.passed { "PASS" } else { "FAIL" },
        r.name,
        t.elapsed().as_secs_f64(),
        r.detail
    );
    r.passed
}

/// Requirement, for each case: the built-in floor and tone laws pass the
/// case's stated requirement (`MimoMixedCheckCase::requirement`).
macro_rules! built_in_passes {
    ($($(#[$m:meta])* $test:ident => $case:ident;)*) => {$(
        $(#[$m])*
        #[test]
        fn $test() {
            assert!(built_in_case(MimoMixedCheckCase::$case));
        }
    )*};
}

built_in_passes! {
    mimo_mixed_check_floor_only => FloorOnly;
    mimo_mixed_check_fixed_tones_on_floor => FixedTonesOnFloor;
    mimo_mixed_check_narrowband_fixed => NarrowbandFixed;
    mimo_mixed_check_narrowband_swept => NarrowbandSwept;
    mimo_mixed_check_level_ladder => LevelLadder;
    mimo_mixed_check_shared_ceiling => SharedCeiling;
    mimo_mixed_check_more_drives_than_controls => MoreDrivesThanControls;
    mimo_mixed_check_transport_delay => TransportDelay;
    mimo_mixed_check_limit_channel => LimitChannel;
}

/// Every required case has a test above; the informational one runs in the
/// whole check below.
#[test]
fn mimo_mixed_check_every_case_is_tested() {
    assert_eq!(MimoMixedCheckCase::ALL.len(), 10);
    assert_eq!(MimoMixedCheckCase::REQUIRED.len(), 9);
    assert_eq!(
        MimoMixedCheckCase::INFORMATIONAL,
        [MimoMixedCheckCase::SweptToneThroughMode]
    );
}

/// Requirement: the whole check, every case in its order, with the built-in
/// floor and tone laws, gives a record that passes and clears the law in
/// either role; the informational swept-tone case is run and its result is
/// in the record, outside the verdict.
#[test]
fn mimo_mixed_the_built_in_laws_pass_the_whole_required_check_in_each_role() {
    const SHA: &str = "cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34cd34";
    let cases: Vec<_> = MimoMixedCheckCase::ALL
        .into_iter()
        .map(|case| {
            let r = run_mimo_mixed_check_case_with(
                case,
                &builtin(case),
                station(case),
                Some(&stopped()),
            )
            .expect("run");
            eprintln!(
                "{} {}: {}",
                if r.passed { "PASS" } else { "FAIL" },
                r.name,
                r.detail
            );
            r
        })
        .collect();
    let record = mimo_mixed_check_record(SHA, "2026-11-21T10:00:00Z", cases);
    let failed: Vec<_> = record
        .cases
        .iter()
        .filter(|c| !c.passed)
        .map(|c| &c.name)
        .collect();
    assert!(record.passed, "required cases failed: {failed:?}");
    assert_eq!(record.cases.len(), MimoMixedCheckCase::REQUIRED.len());
    assert_eq!(record.informational.len(), 1);
    assert_eq!(record.informational[0].name, "swept_tone_through_mode");
    eprintln!(
        "informational swept_tone_through_mode passed {}: {}",
        record.informational[0].passed, record.informational[0].detail
    );
    // The check runs a law in one role with the built-in in the other, so
    // the built-in pair's run is each role's: the record, written under
    // either role's name, clears it.
    for role in [LawRole::Floor, LawRole::Tones] {
        assert_eq!(
            role_record_clears(&CheckStatus::Checked(record.clone()), SHA),
            Ok(()),
            "{}",
            hertzforge_mimo_mixed_laws::mimo_mixed_check_name(role)
        );
    }
}

/// Requirement: a check run times its laws' calls on the clocks it is handed,
/// against the run's own budget. One late reading at t1's engage, where one
/// late call stops the run, ends the fixed-tones case on t1's law fault, as a
/// loaded machine did on the wall clock; the whole check above passes on a
/// stopped clock.
#[test]
fn mimo_mixed_the_check_times_its_laws_on_the_clocks_it_is_handed() {
    let case = MimoMixedCheckCase::FixedTonesOnFloor;
    let late = MimoMixedCheckClocks {
        tones: Arc::new(LateAtFirstEngage(AtomicUsize::new(0))),
        ..stopped()
    };
    let r = run_mimo_mixed_check_case_with(case, &builtin(case), station(case), Some(&late))
        .expect("run");
    eprintln!("{}: {}", r.name, r.detail);
    assert!(!r.passed, "{}", r.detail);
    assert!(
        r.detail
            .contains("ended law_fault (the tone law of t1 faulted: over_budget"),
        "{}",
        r.detail
    );
}

/// A tone law that answers as the built-in, then sends half its drive (6 dB
/// under what the built-in asks).
struct HalfDrive(Arc<dyn MimoSineLawFactory>);

struct HalfDriveLaw(Box<dyn MimoSineLaw + Send>);

impl MimoSineLaw for HalfDriveLaw {
    fn name(&self) -> &str {
        self.0.name()
    }
    fn engage(
        &mut self,
        x: &TickInputs<'_>,
        o: &mut TickOutputs,
        v: &mut LawValues,
    ) -> Result<(), LawFault> {
        self.0.engage(x, o, v)?;
        o.drive.iter_mut().for_each(|d| *d *= 0.5);
        Ok(())
    }
    fn tick(
        &mut self,
        x: &TickInputs<'_>,
        o: &mut TickOutputs,
        v: &mut LawValues,
    ) -> Result<(), LawFault> {
        self.0.tick(x, o, v)?;
        o.drive.iter_mut().for_each(|d| *d *= 0.5);
        Ok(())
    }
}

impl MimoSineLawFactory for HalfDrive {
    fn build(&self, setup: &LawSetup) -> Result<Box<dyn MimoSineLaw + Send>, LawFault> {
        Ok(Box::new(HalfDriveLaw(self.0.build(setup)?)))
    }
    fn describe(&self) -> LawDescriptor {
        self.0.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.0.manifest()
    }
}

/// A harness's check stops no floor law file for the computer's sake; a user's keeps the
/// run's own budget, a share of the loop.
#[test]
fn mimo_mixed_only_a_harness_lifts_a_floor_law_files_budget() {
    use hertzforge_random_laws::{ChoiceError, LawBudgets, MimoLawFactory};
    struct Asked(Arc<dyn MimoLawFactory>, std::sync::Mutex<Vec<LawBudgets>>);
    impl MimoLawFactory for Asked {
        fn identity(&self) -> hertzforge_law_host::LawIdentity {
            self.0.identity()
        }
        fn params(&self) -> &[hertzforge_law_host::Param] {
            self.0.params()
        }
        fn build(
            &self,
            setup: &hertzforge_sdm::law::MimoSetup,
            budgets: LawBudgets,
        ) -> Result<Box<dyn hertzforge_sdm::law::MimoControlLaw + Send>, ChoiceError> {
            self.1.lock().unwrap().push(budgets);
            self.0.build(setup, budgets)
        }
    }
    let case = MimoMixedCheckCase::FloorOnly;
    let asked = |clocks: Option<&MimoMixedCheckClocks>| {
        let mut laws = builtin(case);
        let floor = Arc::new(Asked(laws.floor.clone(), Default::default()));
        laws.floor = floor.clone();
        run_mimo_mixed_check_case_with(case, &laws, station(case), clocks).expect("run");
        let b = floor.1.lock().unwrap()[0];
        assert_eq!(b.call, b.seed);
        b.call
    };
    assert_eq!(asked(Some(&stopped())), CHECK_UNHURRIED);
    assert_eq!(asked(None), std::time::Duration::from_millis(250));
}

/// A computer that holds the check up for longer than a simulated run's usual block budget
/// (a second) fails no law: nothing waits on the check's output, and the law's calls are
/// timed on their own.
#[test]
fn mimo_mixed_a_computer_that_stalls_fails_no_law() {
    /// Says no time passes, and once takes 1.5 s of the computer's to say it.
    struct Stalls(AtomicUsize);
    impl Stalls {
        fn read(&self) -> f64 {
            if self.0.fetch_add(1, Ordering::SeqCst) == 200 {
                std::thread::sleep(std::time::Duration::from_millis(1500));
            }
            0.0
        }
    }
    impl hertzforge_sine::law::LawClock for Stalls {
        fn now_s(&self) -> f64 {
            self.read()
        }
    }
    let case = MimoMixedCheckCase::FixedTonesOnFloor;
    let tones = Arc::new(Stalls(AtomicUsize::new(0)));
    let clocks = MimoMixedCheckClocks {
        tones: tones.clone(),
        ..stopped()
    };
    let r = run_mimo_mixed_check_case_with(case, &builtin(case), station(case), Some(&clocks))
        .expect("run");
    assert!(tones.0.load(Ordering::SeqCst) > 200, "it stalled");
    assert!(r.passed, "{}", r.detail);
}

/// Requirement: a tone law that sends half the drive it should fails the
/// fixed-tones case (its tones sit under their alarm band, or abort).
#[test]
fn mimo_mixed_a_tone_law_that_misses_its_level_fails_the_check() {
    let case = MimoMixedCheckCase::FixedTonesOnFloor;
    let mut laws = builtin(case);
    laws.tones = Arc::new(HalfDrive(laws.tones.clone()));
    let r = run_mimo_mixed_check_case(case, &laws, station(case)).expect("run");
    eprintln!("half-drive law: {}", r.detail);
    assert!(!r.passed);
}

/// A floor law that seeds as the built-in, then stops adapting: every call
/// after its seed answers with its seed at twice the drive power (3 dB over
/// it). A law that only scaled each answer of the built-in would be
/// corrected by the loop itself, its next answer asking less.
struct DoubleFloor(Arc<dyn hertzforge_random_laws::MimoLawFactory>);

struct DoubleFloorLaw(
    Box<dyn hertzforge_sdm::law::MimoControlLaw + Send>,
    Option<hertzforge_sdm::law::MimoLoopOutputs>,
);

fn doubled(
    r: Result<hertzforge_sdm::law::MimoLoopOutputs, hertzforge_sdm::law::LawError>,
) -> Result<hertzforge_sdm::law::MimoLoopOutputs, hertzforge_sdm::law::LawError> {
    r.map(|mut o| {
        let twice = vec![2.0; o.drive.lines()];
        o.drive.scale_lines(&twice).expect("one factor a line");
        o
    })
}

impl hertzforge_sdm::law::MimoControlLaw for DoubleFloorLaw {
    fn needs(&self) -> &[hertzforge_sdm::law::MimoInput] {
        self.0.needs()
    }
    fn shapes(&self) -> &[hertzforge_sdm::law::MimoShape] {
        self.0.shapes()
    }
    fn seed(
        &mut self,
        x: &hertzforge_sdm::law::MimoLoopInputs<'_>,
    ) -> Result<hertzforge_sdm::law::MimoLoopOutputs, hertzforge_sdm::law::LawError> {
        let o = self.0.seed(x)?;
        self.1 = Some(o.clone());
        Ok(o)
    }
    fn iterate(
        &mut self,
        x: &hertzforge_sdm::law::MimoLoopInputs<'_>,
    ) -> Result<hertzforge_sdm::law::MimoLoopOutputs, hertzforge_sdm::law::LawError> {
        self.0.iterate(x)?;
        doubled(
            self.1
                .clone()
                .ok_or_else(|| hertzforge_sdm::law::LawError("iterated before its seed".into())),
        )
    }
}

impl hertzforge_random_laws::MimoLawFactory for DoubleFloor {
    fn identity(&self) -> hertzforge_law_host::LawIdentity {
        self.0.identity()
    }
    fn params(&self) -> &[hertzforge_law_host::Param] {
        self.0.params()
    }
    fn build(
        &self,
        setup: &hertzforge_sdm::law::MimoSetup,
        budget: hertzforge_random_laws::LawBudgets,
    ) -> Result<
        Box<dyn hertzforge_sdm::law::MimoControlLaw + Send>,
        hertzforge_random_laws::ChoiceError,
    > {
        Ok(Box::new(DoubleFloorLaw(self.0.build(setup, budget)?, None)))
    }
}

/// Requirement: a floor law that stops adapting at twice the drive power it
/// should ask fails the floor-only case (its floor sits over its 1 dB band,
/// or aborts).
#[test]
fn mimo_mixed_a_floor_law_that_overdrives_fails_the_check() {
    let case = MimoMixedCheckCase::FloorOnly;
    let mut laws = builtin(case);
    laws.floor = Arc::new(DoubleFloor(laws.floor.clone()));
    let r = run_mimo_mixed_check_case(case, &laws, station(case)).expect("run");
    eprintln!("double-drive floor law: {}", r.detail);
    assert!(!r.passed);
}

/// Run the floor-only case's configuration, its floor's abort band `abort_db`
/// either side, with the overdriving floor law, to its end; the end, and the
/// floor error at the last full-level reading per control.
fn overdriven_floor_run(abort_db: f64) -> (hertzforge_mimo_mixed::service::RunEnd, Vec<f64>) {
    use hertzforge_mimo_mixed::config::{MimoPartBody, PerControl};
    use hertzforge_mimo_mixed::service::MimoMixedService;
    let case = MimoMixedCheckCase::FloorOnly;
    let mut cfg = mimo_mixed_check_config(case);
    for p in &mut cfg.parts {
        if let MimoPartBody::Floor(f) = &mut p.body {
            f.abort_db = PerControl::All((abort_db, abort_db));
        }
    }
    let mut laws = MimoMixedLaws::builtin(&cfg).expect("built-in laws");
    laws.floor = Arc::new(DoubleFloor(laws.floor.clone()));
    let st = mimo_mixed_check_station(case);
    let mut svc = MimoMixedService::new(
        cfg,
        hertzforge_mimo_mixed_laws::mimo_mixed_check_table(&st),
        station(case),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        laws,
    )
    .expect("the service");
    svc.arm().expect("arm");
    svc.identify().expect("identify");
    assert!(svc.coherence_gate().expect("gate"));
    svc.proceed().expect("proceed");
    let mut last = Vec::new();
    while svc.run_chunk().expect("run") {
        let s = svc.status();
        if s.phase == hertzforge_mimo_mixed::service::MimoMixedPhase::FullLevel {
            last = s.floor_error_db.clone();
        }
    }
    (svc.end().cloned().expect("an end"), last)
}

/// Requirement: the run's own floor envelope stands behind the check. The
/// overdriving floor law holds the floor about 3 dB high: inside the floor's
/// default abort band (6 dB either side) the run completes (the check fails
/// it on its 1 dB requirement); with an abort band of 2.5 dB the same law
/// ends the run `floor_envelope`.
#[test]
fn mimo_mixed_a_floor_held_high_trips_the_envelope_only_past_its_abort_band() {
    let (e, err) = overdriven_floor_run(hertzforge_mimo_mixed::config::DEFAULT_FLOOR_ABORT_DB.0);
    eprintln!(
        "abort band 6 dB: ended {} ({}); floor error {err:?} dB",
        e.name, e.words
    );
    assert_eq!(e.name, "completed", "{e:?}");
    assert!(err.iter().all(|x| *x > 2.5 && *x < 6.0), "{err:?}");
    let (e, _) = overdriven_floor_run(2.5);
    eprintln!("abort band 2.5 dB: ended {} ({})", e.name, e.words);
    assert_eq!(e.name, "floor_envelope", "{e:?}");
    assert_eq!(e.part.as_deref(), Some("floor"), "{e:?}");
}
