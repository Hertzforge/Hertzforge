//! A stored model held by a TWR run in place of its identification: the check burst, the
//! response taken from the model, and the first drive made from it.

mod common;

use common::{config, player, sim_backend, Tapped, Twisted, FS};
use hertzforge_dsp::check_burst::{peak_of, BurstEnd, CheckBurst, StoredResponse};
use hertzforge_hal::Backend;
use hertzforge_twr::player::BackendReferencePlayer;
use hertzforge_twr::service::Advanced;
use hertzforge_twr::sysid::Excitation;
use hertzforge_twr::{identification_drive, TripKind, TwrConfig, TwrService, TwrState};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;

type Svc<B> = TwrService<BackendReferencePlayer<B>>;

fn service<B: Backend>(backend: B, cfg: TwrConfig) -> Svc<B> {
    TwrService::new(player(backend), cfg).unwrap()
}

/// What a run's own identification of the plant would be stored as.
fn model() -> StoredResponse {
    let mut s = service(sim_backend(), config());
    s.advance().unwrap();
    let found = &s.identified().expect("an identification").spectra;
    let (h, coherence) = found.response(0);
    StoredResponse {
        channels: found.channels.clone(),
        h: vec![h],
        coherence: vec![Some(coherence)],
        known: vec![true],
        drive_vrms: found.drive_rms(s.identification_band()),
    }
}

/// Every step of the burst and its record.
fn burst<B: Backend>(s: &mut Svc<B>, m: &StoredResponse) -> CheckBurst {
    s.arm_station().unwrap();
    s.begin_check_burst(m).unwrap();
    loop {
        match s.check_burst_step().unwrap() {
            None => assert_eq!(s.state(), TwrState::Configured, "{:?}", s.status().trip),
            Some(BurstEnd::Recorded(b)) => return *b,
            Some(other) => panic!("{other:?}"),
        }
    }
}

/// The rms error of the next play, percent.
fn next_error<B: Backend>(s: &mut Svc<B>) -> f64 {
    match s.advance().unwrap() {
        Advanced::Iteration(r) => r.metrics.rms_error_pct,
        other => panic!("{other:?}"),
    }
}

/// The model with a response `s` seconds earlier than it measured.
fn earlier(m: &StoredResponse, s: f64) -> StoredResponse {
    let mut m = m.clone();
    let lines = m.h[0].len();
    for (k, h) in m.h[0].iter_mut().enumerate() {
        let turn = std::f64::consts::TAU * k as f64 * FS / (2 * (lines - 1)) as f64 * s;
        *h = (
            h.0 * turn.cos() - h.1 * turn.sin(),
            h.0 * turn.sin() + h.1 * turn.cos(),
        );
    }
    m
}

#[test]
fn a_model_gives_the_first_drive_an_identification_would() {
    let mut own = service(sim_backend(), config());
    own.advance().unwrap();
    let from_scratch = next_error(&mut own);

    let m = model();
    let mut s = service(sim_backend(), config());
    let b = burst(&mut s, &m);
    assert!(b.seconds > 40.0 && b.spectra.frames >= 16);
    let r = s.adopt_model(&m, &b, 0.0).unwrap();
    assert!(matches!(r, Advanced::SysId { .. }));
    assert_eq!(s.state(), TwrState::Iterating);
    assert!(s.model_held() && s.identified().is_none());
    let held = next_error(&mut s);
    println!("first play: {from_scratch:.2} % from scratch, {held:.2} % on the model");
    // The first drive backs off by 6 dB, so half of the response is missing in both.
    assert!((held - from_scratch).abs() < 1.0);
    s.run_to_completion(200).unwrap();
    assert_eq!(s.state(), TwrState::Complete);
}

#[test]
fn the_models_phase_is_turned_to_the_lag_the_burst_measured() {
    let m = model();
    let mut first = Vec::new();
    // Three quarters of a frame: no whole-frame lag takes it out.
    let d = 0.75 / FS;
    for (m, delay_s) in [(m.clone(), 0.0), (earlier(&m, d), d), (earlier(&m, d), 0.0)] {
        let mut s = service(sim_backend(), config());
        let b = burst(&mut s, &m);
        s.adopt_model(&m, &b, delay_s).unwrap();
        first.push(next_error(&mut s));
    }
    println!("first play, percent: {first:?}");
    assert!((first[1] - first[0]).abs() < 0.1, "{first:?}");
    assert!(first[2] > first[0] + 1.0, "{first:?}");
}

/// The lag is the burst's last play's: a step's reading of a delay that has moved since is
/// not kept for the test.
#[test]
fn each_play_of_the_burst_measures_the_lag_afresh() {
    let m = model();
    let mut s = service(Twisted::new(sim_backend(), 1, 1.0, 30), config());
    s.arm_station().unwrap();
    s.begin_check_burst(&m).unwrap();
    s.check_burst_step().unwrap();
    let first = s.lag_frames().unwrap();
    while s.check_burst_step().unwrap().is_none() {}
    assert_eq!(s.lag_frames(), Some(first + 30));
}

/// Not in rms alone: the burst is far longer than the identification, and noise goes far
/// further over its rms than a chirp does.
#[test]
fn a_burst_is_never_louder_than_the_model_the_identification_or_the_test() {
    let quiet = 0.05 * config().sysid.drive_rms;
    for excitation in [Excitation::Random, Excitation::LogChirp] {
        for (model_vrms, want) in [(quiet, Some(quiet)), (3.0, None)] {
            for scale in [1.0, 20.0] {
                let mut m = model();
                m.drive_vrms = model_vrms;
                let mut cfg = config();
                cfg.sysid.excitation = excitation;
                cfg.reference.samples.iter_mut().for_each(|v| *v *= scale);
                let own = identification_drive(&cfg.sysid, FS);
                let mut s = service(sim_backend(), cfg);
                let test = peak_of(&s.prepared_reference().samples);
                let b = burst(&mut s, &m);
                let (rms, peak) = s.burst_drive().unwrap();
                assert_eq!((rms, peak), (b.drive_rms, b.drive_peak));
                if let Some(want) = want {
                    assert!((rms / want - 1.0).abs() < 0.05, "{rms}");
                }
                println!(
                    "{excitation:?} test x{scale}: drive {rms:.4} V rms {peak:.4} V peak, own \
                     {:.4} and {:.4}; response peak {:.3} g, the test's {test:.3} g",
                    own.rms, own.peak, b.response_peak[0]
                );
                assert!(rms <= 1.01 * own.rms && peak <= 1.001 * own.peak);
                assert!(b.response_peak[0] <= test);
                if want.is_none() && scale > 1.0 {
                    // Far under so loud a test, the identification's own level is played.
                    let of = (rms / own.rms).max(peak / own.peak);
                    assert!(of > 0.95, "{of}");
                }
            }
        }
    }
}

#[test]
fn a_response_far_over_the_prediction_ends_the_burst_at_its_first_step() {
    let mut m = model();
    m.h[0].iter_mut().for_each(|h| *h = (h.0 * 0.1, h.1 * 0.1));
    let mut s = service(sim_backend(), config());
    s.arm_station().unwrap();
    s.begin_check_burst(&m).unwrap();
    let Some(BurstEnd::OverPrediction { step_db, .. }) = s.check_burst_step().unwrap() else {
        panic!("the burst went on");
    };
    assert_eq!(step_db, -20.0);
    assert!(s.check_burst_step().is_err(), "nothing more is played");
}

#[test]
fn a_protection_ends_the_run_during_a_burst() {
    let m = model();
    let mut cfg = config();
    // Over the first steps' peaks and under the record's.
    cfg.limits.max_drive_vpk = Some(0.6 * some_burst(&m).drive_peak);
    let mut s = service(sim_backend(), cfg);
    s.arm_station().unwrap();
    s.begin_check_burst(&m).unwrap();
    let mut played = 0;
    while s.state() == TwrState::Configured {
        assert!(s.check_burst_step().unwrap().is_none());
        played += 1;
    }
    assert!(played > 1);
    assert_eq!(s.state(), TwrState::Aborted);
    let trip = s.status().trip.expect("a trip");
    assert!(matches!(trip.kind, TripKind::DriveVpk { .. }), "{trip:?}");
    assert!(s.adopt_model(&m, &some_burst(&m), 0.0).is_err());
}

/// The burst's first play after a run that completed is the one a fresh run plays: up from
/// nothing, and none of the drive the run ended on is left in it.
#[test]
fn a_burst_after_a_run_starts_from_zero_drive() {
    let m = model();
    let (tapped, drive) = Tapped::new(sim_backend());
    let mut s = service(tapped, config());
    s.arm_station().unwrap();
    let first = |s: &mut Svc<Tapped>| {
        s.begin_check_burst(&m).unwrap();
        drive.lock().unwrap().clear();
        assert!(s.check_burst_step().unwrap().is_none());
        let of = drive.lock().unwrap().clone();
        loop {
            match s.check_burst_step().unwrap() {
                Some(BurstEnd::Recorded(b)) => return (of, b),
                None => {}
                Some(other) => panic!("{other:?}"),
            }
        }
    };
    let (before, b) = first(&mut s);
    s.adopt_model(&m, &b, 0.0).unwrap();
    drive.lock().unwrap().clear();
    s.run_to_completion(200).unwrap();
    assert_eq!(s.state(), TwrState::Complete);
    let run = drive.lock().unwrap().clone();
    let (after, _) = first(&mut s);
    let peak = |of: &[f32]| of.iter().fold(0.0f32, |p, v| p.max(v.abs()));
    assert_eq!(run.last(), Some(&0.0), "the run ends at zero");
    assert_eq!(after[0], 0.0, "the burst starts at zero");
    assert!(peak(&before) > 0.0 && peak(&run) > peak(&before));
    assert_eq!(after, before, "the same play, sample for sample");
}

fn some_burst(m: &StoredResponse) -> CheckBurst {
    let mut s = service(sim_backend(), config());
    burst(&mut s, m)
}

#[test]
fn a_stop_ends_a_burst_where_it_is() {
    let m = model();
    let stop = Arc::new(AtomicBool::new(false));
    let raise = stop.clone();
    let watched = player(sim_backend())
        .with_cancel_flag(stop)
        .with_play_observer(Arc::new(move |p| {
            if p.frames_done > 4000 {
                raise.store(true, Ordering::Relaxed);
            }
        }));
    let mut s = TwrService::new(watched, config()).unwrap();
    s.arm_station().unwrap();
    s.begin_check_burst(&m).unwrap();
    assert!(s.check_burst_step().is_err());
    assert_eq!(s.state(), TwrState::Stopped);
    assert!(!s.model_held());
    let station = s.status().station_frames;
    assert!((4000..12_000).contains(&station), "{station}");
}

#[test]
fn a_model_that_is_not_coherent_enough_holds_as_an_identification_does() {
    let mut m = model();
    m.coherence = vec![Some(vec![0.5; m.h[0].len()])];
    let mut s = service(sim_backend(), config());
    let b = burst(&mut s, &m);
    assert!(s.adopt_model(&m, &b, 0.0).is_err());
    assert_eq!(s.state(), TwrState::CoherenceHold);
    assert!(!s.model_held());
}

/// 25 Hz lies between two lines of 4 Hz. The model holds the lines inside the band; the
/// one past the edge, which the record's lines are read against too, is not left empty.
#[test]
fn a_band_edge_between_two_lines_is_not_read_against_an_empty_line() {
    let m = model();
    let mut s = service(sim_backend(), config());
    let (lo, hi) = s.identification_band();
    assert_eq!((lo, hi), (7, 376));
    let mut inside = m.clone();
    for (k, h) in inside.h[0].iter_mut().enumerate() {
        if !(lo..hi).contains(&k) {
            *h = (f64::NAN, f64::NAN);
        }
    }
    let b = burst(&mut s, &inside);
    s.adopt_model(&inside, &b, 0.0).unwrap();
    let mag = s.frf_mag();
    assert_eq!(mag[lo - 1].1, mag[lo].1);
    assert_eq!(mag[hi].1, mag[hi - 1].1);
    assert_eq!(mag[lo - 2].1, 0.0);
    next_error(&mut s);
}
