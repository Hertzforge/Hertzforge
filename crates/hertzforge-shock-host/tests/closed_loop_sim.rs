//! The classical closed loop on the simulator: identification in volts, the
//! review hold, the built-in law's seed and corrections, the ladder advancing
//! on a passing pulse, and the drive in volts.
//!
//! The plants are the law check's: a wire, one mode at 400 Hz (Q 10), the
//! simulated station's two modes (200 and 550 Hz, Q 2.5) under a terminal-peak
//! sawtooth of 6 ms, one mode behind a 2 ms delay, and a wire whose identified
//! gain the core scales +3 dB before inverting it. Every run is AUTO
//! `[-12, -9, -6, -3, 0]` dB with `[1, 1, 1, 1, 3]` pulses, advancing on a
//! pass, at most 5 pulses a rung, MIL-STD-810 Method 516.

use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::shock::{CompensationConfig, CompensationShape};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_shock_common::{LadderAdvance, ShockLevelSchedule};
use hertzforge_shock_host::service::firer::FireControl;
use hertzforge_shock_host::service::pacer::VirtualPacer;
use hertzforge_shock_host::service::report::EventKind;
use hertzforge_shock_host::{
    BackendPulseFirer, ClassicalControl, ClassicalPulseSpec, ClassicalShape, ClassicalShockService,
    ClassicalTestConfig, HeldReason, Polarity, PulseFirer, RunState,
};

const FS: f64 = 5120.0;

type Svc = ClassicalShockService<BackendPulseFirer<SimBackend>>;

fn spec(shape: ClassicalShape, ms: f64) -> ClassicalPulseSpec {
    let mut spec = ClassicalPulseSpec::new(shape, 20.0, ms);
    spec.compensation = CompensationConfig {
        shape: CompensationShape::Rectangular,
        pre_frac: 4.0,
        post_frac: 4.0,
        symmetric: true,
    };
    spec
}

fn config(spec: ClassicalPulseSpec) -> ClassicalTestConfig {
    let mut cfg = ClassicalTestConfig::new(spec);
    cfg.fs_hz = FS;
    // The plants are about 1 g per volt: the 20 g pulse needs about 20 V.
    let mut control = ClassicalControl::new(FS, 30.0, 40.0);
    control.sysid.duration_s = 2.0;
    control.sysid.nfft = 2048;
    cfg.control = Some(control);
    cfg.schedule = ShockLevelSchedule {
        pulses_per_level: vec![1, 1, 1, 1, 3],
        advance: LadderAdvance::OnPass,
        ..ShockLevelSchedule::auto_default()
    };
    cfg
}

fn service(cfg: ClassicalTestConfig, plant: SimConfig, tag: &str) -> Svc {
    noisy_service(cfg, plant, tag, 0.0)
}

/// [`service`] with `noise` EU rms per sample on the measured response.
fn noisy_service(cfg: ClassicalTestConfig, plant: SimConfig, tag: &str, noise: f64) -> Svc {
    #[allow(deprecated)]
    let mut table = ChannelTable::nonuniform_default_8ch();
    // The seed's 5 g control input cannot read these pulses.
    table.channels[0].range_max = 100.0;
    let backend = plant
        .sample_rate_hz(FS)
        .noise_level(noise)
        .shared_clock(true)
        .build();
    let firer = BackendPulseFirer::new(
        backend,
        table.clone(),
        hertzforge_module_abi::StationClass::HertzforgeSim,
    )
    .unwrap();
    let mut s = ClassicalShockService::new(
        cfg,
        table,
        firer,
        Some(std::env::temp_dir().join(format!(
            "hertzforge-shock-closed-{tag}-{}",
            std::process::id()
        ))),
    )
    .unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    s
}

/// Arm, identify, review, proceed, run the schedule.
fn run(mut s: Svc) -> Svc {
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    assert_eq!(s.identify().unwrap(), RunState::AwaitingReview);
    assert_eq!(s.proceed().unwrap(), RunState::Firing);
    s.run_auto(100).unwrap();
    s
}

/// The first passing pulse (from 1) and its level, and the full-level verdicts.
fn summary(s: &Svc) -> (Option<(usize, f64)>, Vec<bool>) {
    let rows = s.report_data().pulses;
    let first = rows
        .iter()
        .position(|r| r.tolerance_overall == Some(true))
        .map(|i| (i + 1, rows[i].scheduled_level_db));
    let full = rows
        .iter()
        .filter(|r| r.scheduled_level_db == 0.0)
        .map(|r| r.tolerance_overall == Some(true))
        .collect();
    (first, full)
}

fn assert_converges(s: &Svc, by_pulse: usize, what: &str) {
    assert_eq!(s.state(), RunState::Stopped, "{what}: {:?}", s.trip());
    let (first, full) = summary(s);
    let (n, level) = first.unwrap_or_else(|| panic!("{what}: no pulse passed"));
    assert!(
        n <= by_pulse && level == -12.0,
        "{what}: first pass {n} at {level}"
    );
    assert_eq!(full, vec![true; 3], "{what}: every full-level pulse passes");
    let law = s.report_data().law.unwrap();
    assert_eq!((law.misses, law.refused), (0, 0), "{what}");
}

#[test]
fn on_a_wire_every_pulse_passes_the_first_included() {
    let s = run(service(
        config(spec(ClassicalShape::HalfSine, 11.0)),
        SimConfig::new().resonances(Vec::new()).feedthrough(1.0),
        "wire",
    ));
    assert_eq!(s.state(), RunState::Stopped);
    let rows = s.report_data().pulses;
    assert_eq!(rows.len(), 7);
    assert!(rows.iter().all(|r| r.tolerance_overall == Some(true)));
    // Full level on a 1 g per volt wire is 20 V: the drive is in volts.
    let last = rows.last().unwrap();
    assert!((last.drive_vpk.unwrap() - 20.0).abs() < 0.2, "{last:?}");
    assert!(last.error_pct.unwrap() < 5.0, "{last:?}");
}

#[test]
fn one_mode_passes_by_the_third_pulse() {
    let s = run(service(
        config(spec(ClassicalShape::HalfSine, 11.0)),
        SimConfig::new().resonance(400.0, 10.0).feedthrough(1.0),
        "one-mode",
    ));
    assert_converges(&s, 3, "one mode");
}

#[test]
fn the_station_plant_passes_a_haversine_by_the_third_pulse() {
    let s = run(service(
        config(spec(ClassicalShape::Haversine, 6.0)),
        SimConfig::new()
            .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
            .feedthrough(1.0),
        "station",
    ));
    assert_converges(&s, 3, "station plant");
}

#[test]
fn a_transport_delay_passes_by_the_third_pulse() {
    let s = run(service(
        config(spec(ClassicalShape::HalfSine, 11.0)),
        SimConfig::new()
            .resonance(400.0, 10.0)
            .feedthrough(1.0)
            .transport_delay_samples((0.002 * FS).round() as usize),
        "delay",
    ));
    assert_converges(&s, 3, "delay");
}

#[test]
fn an_identification_error_is_corrected_within_the_first_rung() {
    // The case gives its first rung eight pulses: at the default beta of 0.5
    // a 3 dB error leaves 0.65 of the error after each pulse, and a pulse
    // passes once the error is under about 4% (the compensated pulse's own
    // velocity change sits 6% under the nominal, inside the 10% tolerance).
    let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
    cfg.schedule.max_pulses_per_level = 8;
    let s = run(service(
        cfg,
        SimConfig::new().resonances(Vec::new()).feedthrough(1.0),
        "id-error",
    )
    .with_identification_scale_db(3.0));
    let rows = s.report_data().pulses;
    // The core believes the plant 3 dB hotter: the seed plays 29% low.
    assert!((rows[0].peak_ratio.unwrap() - 10f64.powf(-3.0 / 20.0)).abs() < 0.01);
    assert_eq!(rows[0].tolerance_overall, Some(false));
    let (first, _) = summary(&s);
    let (n, level) = first.expect("the law corrects it");
    assert!(n <= 8 && level == -12.0, "first pass {n} at {level}");
    assert!(n > 1, "the first pulse is the uncorrected one");
    assert_eq!(s.state(), RunState::Stopped, "{:?}", s.trip());
}

/// The first pulse on a wire through `noise` EU rms of response noise, the
/// identification 32 s long: the identification's band-mean coherence, and the
/// first pulse's drive peak (V) and measured over commanded peak.
fn first_pulse_through_noise(noise: f64) -> (f64, f64, f64) {
    let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
    cfg.control.as_mut().unwrap().sysid.duration_s = 32.0;
    let s = run(noisy_service(
        cfg,
        SimConfig::new()
            .resonances(Vec::new())
            .feedthrough(1.0)
            .seed(0x5E_ED_0C_0E),
        &format!("noise-{noise}"),
        noise,
    ));
    let data = s.report_data();
    let coherence = data.identification.as_ref().unwrap().coherence_mean;
    let first = &data.pulses[0];
    (
        coherence,
        first.drive_vpk.unwrap(),
        first.peak_ratio.unwrap(),
    )
}

/// The seed's drive is the pulse through the inverse of the identified gain.
/// Read as `sqrt(Gyy/Gxx)`, response noise puts that gain high by
/// `1/sqrt(coherence)`, which the 0.9 per-bin floor lets through, and the first
/// pulse plays that much low: at band coherence 0.9155 the drive was -0.445 dB
/// and the measured peak -0.400 dB from the clean run's. The H1 estimate
/// `|Gxy|/Gxx` is not biased by it (-0.070 and -0.027 dB).
#[test]
fn response_noise_does_not_lower_the_first_pulse() {
    let (_, clean_drive, clean_peak) = first_pulse_through_noise(1e-4);
    let (coh, drive, peak) = first_pulse_through_noise(0.017);
    let drive_db = 20.0 * (drive / clean_drive).log10();
    let peak_db = 20.0 * (peak / clean_peak).log10();
    eprintln!(
        "coherence {coh:.4}: drive {drive:.4} V pk ({drive_db:+.3} dB), \
         peak ratio {peak:.4} ({peak_db:+.3} dB) against the clean run's"
    );
    assert!(
        (0.9..0.95).contains(&coh),
        "band coherence {coh:.4}: the case needs it over the floor and under 0.95"
    );
    assert!(
        drive_db.abs() < 0.15,
        "the first pulse's drive is {drive_db:+.3} dB from the clean run's"
    );
    assert!(
        peak_db.abs() < 0.15,
        "the first pulse's peak is {peak_db:+.3} dB from the clean run's"
    );
}

#[test]
fn a_negative_pulse_is_driven_negative_and_judged_sign_corrected() {
    let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
    cfg.control.as_mut().unwrap().polarity = Polarity::Negative;
    let s = run(service(
        cfg,
        SimConfig::new().resonance(400.0, 10.0).feedthrough(1.0),
        "negative",
    ));
    assert_converges(&s, 3, "negative");
    let v = s.pulse_view(0).unwrap();
    let (lo, hi) = v
        .measured
        .iter()
        .fold((0.0f64, 0.0f64), |(a, b), &x| (a.min(x), b.max(x)));
    assert!(-lo > 2.0 * hi, "the measured pulse points down: {lo} {hi}");
}

#[test]
fn identification_holds_when_coherence_is_under_the_floor() {
    // Noise far over the identification drive.
    #[allow(deprecated)]
    let mut table = ChannelTable::nonuniform_default_8ch();
    // The seed's 5 g control input cannot read these pulses.
    table.channels[0].range_max = 100.0;
    let noisy = SimConfig::new()
        .resonances(Vec::new())
        .feedthrough(1.0)
        .sample_rate_hz(FS)
        .noise_level(0.1)
        .shared_clock(true)
        .build();
    let firer = BackendPulseFirer::new(
        noisy,
        table.clone(),
        hertzforge_module_abi::StationClass::HertzforgeSim,
    )
    .unwrap();
    let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
    cfg.control.as_mut().unwrap().sysid.drive_rms = 1e-6;
    let mut s = ClassicalShockService::new(
        cfg,
        table,
        firer,
        Some(std::env::temp_dir().join("hertzforge-shock-closed-held")),
    )
    .unwrap();
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    assert_eq!(s.identify().unwrap(), RunState::Held);
    match s.status().held {
        Some(HeldReason::LowCoherence { mean, floor }) => assert!(mean < floor),
        h => panic!("{h:?}"),
    }
    assert!(s.report_data().pulses.is_empty());
    assert!(s.proceed().is_err(), "a held run does not proceed");
}

#[test]
fn identification_holds_when_the_trusted_bins_miss_the_reference() {
    // A correction band of 1-2 kHz leaves the 11 ms half-sine's energy out.
    let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
    let c = cfg.control.as_mut().unwrap();
    c.band_lo_hz = 1000.0;
    c.band_hi_hz = 2000.0;
    c.sysid.f_lo_hz = 1000.0;
    c.sysid.f_hi_hz = 2000.0;
    let mut s = service(
        cfg,
        SimConfig::new().resonances(Vec::new()).feedthrough(1.0),
        "out-of-band",
    );
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    assert_eq!(s.identify().unwrap(), RunState::Held);
    assert!(matches!(
        s.status().held,
        Some(HeldReason::ReferenceOutOfBand { coverage, min }) if coverage < min
    ));
}

/// The bench's pulse (0.4 g, 11 ms half-sine, rectangular shoulders 4 x T)
/// at 51.2 kHz on a 1 g per volt wire: the predicted full-level drive and
/// pk-pk displacement the core states at proceed, the numbers the bench's
/// drive-abort and predicted-kinematics rows are set from.
#[test]
fn the_bench_pulse_is_predicted_at_0_4_volts_and_its_stroke_is_stated() {
    let fs = 51_200.0;
    let mut spec = spec(ClassicalShape::HalfSine, 11.0);
    spec.amplitude_g = 0.4;
    let mut cfg = ClassicalTestConfig::new(spec);
    cfg.fs_hz = fs;
    let mut control = ClassicalControl::new(fs, 0.5, 0.8);
    control.sysid.duration_s = 1.0;
    control.review_hold = false;
    cfg.control = Some(control);
    #[allow(deprecated)]
    let mut table = ChannelTable::nonuniform_default_8ch();
    // The seed's 5 g control input cannot read these pulses.
    table.channels[0].range_max = 100.0;
    let backend = SimConfig::new()
        .resonances(Vec::new())
        .feedthrough(1.0)
        .sample_rate_hz(fs)
        .noise_level(0.0)
        .shared_clock(true)
        .build();
    let firer = BackendPulseFirer::new(
        backend,
        table.clone(),
        hertzforge_module_abi::StationClass::HertzforgeSim,
    )
    .unwrap();
    let mut s = ClassicalShockService::new(
        cfg,
        table,
        firer,
        Some(std::env::temp_dir().join("hertzforge-shock-closed-bench")),
    )
    .unwrap();
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    assert_eq!(s.identify().unwrap(), RunState::Firing);
    let p = s.status().prediction.unwrap();
    assert!((p.drive_vpk - 0.4).abs() < 0.004, "{p:?}");
    // X0: the reference's own stroke is 0.6718 in at 20 g (0.01344 in at
    // 0.4 g); the prediction is within 3% of it.
    assert!(
        (p.displacement_pk_pk_in / 0.013436 - 1.0).abs() < 0.03,
        "{p:?}"
    );
    eprintln!(
        "bench X0 = {:.5} in pk-pk, drive {:.4} V pk",
        p.displacement_pk_pk_in, p.drive_vpk
    );
    s.stop().unwrap();
}

/// The first drive does not depend on bins the identification did not excite.
/// On a shaker bench (2026-12-02) the identification covered 10 Hz to 2 kHz
/// and the correction band ran to 5 kHz: above 2 kHz the identified gain was
/// noise over nothing (8,800 to 68,000 g/V against a real 133 g/V peak), and
/// the inverse's regularization, set from that peak, seeded a full-level drive
/// about fifty times too small. Here the same shape on a wire with a little
/// noise: the seed must match the one identified over the whole band.
#[test]
fn bins_the_identification_did_not_excite_do_not_shrink_the_seed() {
    let seed = |sysid_hi_hz: f64| {
        let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
        let c = cfg.control.as_mut().unwrap();
        c.sysid.f_lo_hz = 10.0;
        c.sysid.f_hi_hz = sysid_hi_hz;
        c.band_lo_hz = 10.0;
        c.band_hi_hz = 2000.0;
        c.min_band_energy = 0.5;
        c.review_hold = false;
        #[allow(deprecated)]
        let mut table = ChannelTable::nonuniform_default_8ch();
        // The seed's 5 g control input cannot read these pulses.
        table.channels[0].range_max = 100.0;
        let backend = SimConfig::new()
            .resonances(Vec::new())
            .feedthrough(1.0)
            .sample_rate_hz(FS)
            .noise_level(1e-4)
            .shared_clock(true)
            .build();
        let firer = BackendPulseFirer::new(
            backend,
            table.clone(),
            hertzforge_module_abi::StationClass::HertzforgeSim,
        )
        .unwrap();
        let mut s = ClassicalShockService::new(
            cfg,
            table,
            firer,
            Some(std::env::temp_dir().join(format!(
                "hertzforge-shock-closed-band-{sysid_hi_hz}-{}",
                std::process::id()
            ))),
        )
        .unwrap();
        s.set_pacer(Box::new(VirtualPacer::new(0.010)));
        s.assess_feasibility().unwrap();
        s.arm().unwrap();
        s.identify().unwrap();
        let p = s.status().prediction.unwrap();
        s.stop().ok();
        (p.drive_vpk, p.velocity_pk_ips, p.displacement_pk_pk_in)
    };
    let whole = seed(2000.0);
    let part = seed(800.0);
    eprintln!("identified to 2 kHz: {whole:?}; to 800 Hz: {part:?} (drive V pk, velocity in/s, displacement in)");
    assert!(
        (part.0 / whole.0 - 1.0).abs() < 0.1,
        "identified to 800 Hz of a 2 kHz band, the seed is {:.4} V pk against {:.4}",
        part.0,
        whole.0
    );
    // The kinematics predicted for that drive do not run through the unexcited
    // bins either (on the bench: 96 in/s predicted for a pulse of about 11).
    assert!(
        (part.1 / whole.1 - 1.0).abs() < 0.1,
        "predicted velocity {:.3} in/s against {:.3}",
        part.1,
        whole.1
    );
    assert!(
        (part.2 / whole.2 - 1.0).abs() < 0.1,
        "predicted displacement {:.5} in against {:.5}",
        part.2,
        whole.2
    );
}

/// The simulator as a station that holds the drive itself (`holds`), or as the
/// same station that does not say so.
struct Late {
    inner: SimBackend,
    holds: bool,
}

impl Backend for Late {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn reserve_frames(&self) -> usize {
        let whole = self.inner.reserve_frames();
        if self.holds {
            whole / 4
        } else {
            whole
        }
    }
    /// Open again for a second run, which the simulator takes only once closed.
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.close()?;
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    /// The next play is heard as late as the last, as on every station that holds the drive.
    fn pause(&mut self) -> Result<bool, HalError> {
        self.stop().map(|()| self.holds)
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
}

/// A run on a wire heard `late` frames after it is driven, identified in blocks
/// of 0.1 s: the state it ended in, the identification's coherence, the first
/// pulse's error in percent and the delay the log states.
fn heard_late(late: usize, holds: bool) -> (RunState, f64, Option<f64>, Option<String>) {
    let mut cfg = config(spec(ClassicalShape::HalfSine, 11.0));
    let sysid = &mut cfg.control.as_mut().unwrap().sysid;
    sysid.nfft = 512;
    cfg.control.as_mut().unwrap().review_hold = false;
    #[allow(deprecated)]
    let mut table = ChannelTable::nonuniform_default_8ch();
    // The seed's 5 g control input cannot read these pulses.
    table.channels[0].range_max = 100.0;
    let inner = SimConfig::new()
        .resonances(Vec::new())
        .feedthrough(1.0)
        .transport_delay_samples(late)
        .sample_rate_hz(FS)
        .noise_level(0.0)
        .shared_clock(true)
        .build();
    let class = hertzforge_module_abi::StationClass::HertzforgeSim;
    let firer = BackendPulseFirer::new(Late { inner, holds }, table.clone(), class).unwrap();
    let dir = std::env::temp_dir().join(format!(
        "hertzforge-shock-late-{late}-{holds}-{}",
        std::process::id()
    ));
    let mut s = ClassicalShockService::new(cfg, table, firer, Some(dir)).unwrap();
    s.set_pacer(Box::new(VirtualPacer::new(0.010)));
    s.assess_feasibility().unwrap();
    s.arm().unwrap();
    if s.identify().unwrap() == RunState::Firing {
        s.run_auto(100).unwrap();
    }
    let data = s.report_data();
    let said = s.log().events().iter().find_map(|e| match &e.kind {
        EventKind::Note { text } if text.contains("ms late") => Some(text.clone()),
        _ => None,
    });
    (
        s.state(),
        data.identification.as_ref().unwrap().coherence_mean,
        data.pulses.first().and_then(|p| p.error_pct),
        said,
    )
}

/// The delay is measured at the identification and taken off every play, so a run
/// heard 20 ms late in blocks of 0.1 s is the run that is not late. Left in, 10 ms
/// of it holds the run before its first pulse.
#[test]
fn a_station_that_holds_the_drive_is_read_as_late_as_it_is_heard() {
    let (end, coherence, error, said) = heard_late(0, true);
    assert_eq!((end, said), (RunState::Stopped, None));
    let error = error.unwrap();
    for (late, ms) in [(20, "3.91 ms"), (51, "9.96 ms"), (102, "19.92 ms")] {
        let (end, c, e, said) = heard_late(late, true);
        assert_eq!(end, RunState::Stopped, "{late} frames late");
        assert!(said.unwrap().contains(ms), "{late} frames are {ms}");
        assert!((c - coherence).abs() < 1e-6, "{late}: {c} for {coherence}");
        let e = e.unwrap();
        assert!((e - error).abs() < 1e-3, "{late}: {e} % for {error} %");
    }
    let (end, c, pulse, said) = heard_late(51, false);
    assert_eq!((end, pulse, said), (RunState::Held, None, None), "{c}");
}

/// Sample `k` of a play is sample `k` of its drive once the delay is set, no
/// sample of it is lost, and the next run is read as it comes. A station that
/// begins its output and input together is never read late.
#[test]
fn a_set_delay_moves_what_is_read_until_the_next_arm() {
    let drive: Vec<f64> = (0..600).map(|i| f64::from(i % 97) / 100.0).collect();
    for (holds, moved) in [(true, 20), (false, 0)] {
        #[allow(deprecated)]
        let table = ChannelTable::nonuniform_default_8ch();
        let inner = SimConfig::new()
            .resonances(Vec::new())
            .feedthrough(1.0)
            .transport_delay_samples(20)
            .sample_rate_hz(FS)
            .noise_level(0.0)
            .shared_clock(true)
            .build();
        let class = hertzforge_module_abi::StationClass::HertzforgeSim;
        let mut f = BackendPulseFirer::new(Late { inner, holds }, table, class).unwrap();
        let play = |f: &mut BackendPulseFirer<Late>| {
            let heard = f.fire(&drive, 0.0, &mut FireControl::none());
            heard.unwrap().unwrap()
        };
        let reads = |heard: &[f64], late: usize| {
            assert_eq!(heard.len(), drive.len());
            let off = heard[late..].iter().zip(&drive).map(|(h, d)| (h - d).abs());
            off.fold(0.0, f64::max) < 1e-6
        };
        f.arm().unwrap();
        assert!(reads(&play(&mut f), 20));
        f.set_delay_frames(20);
        assert!(reads(&play(&mut f), 20 - moved), "holds: {holds}");
        f.set_delay_frames(1 << 20);
        assert_eq!(play(&mut f).len(), drive.len());
        f.arm().unwrap();
        assert!(
            reads(&play(&mut f), 20),
            "the last run's delay is not this one's"
        );
    }
}
