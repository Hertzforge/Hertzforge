//! The identification's plant gain is not biased by response noise, so the
//! first play lands the response on the reference.
//!
//! The first drive is the reference through the regularized inverse of the
//! identified FRF. Estimated as `sqrt(Gyy/Gxx)`, response noise reads the gain
//! high by `1/sqrt(coherence)`: about 4% at coherence 0.92, a bias the 0.9
//! per-bin coherence floor lets through, so the first drive and the first
//! response start that much low. The H1 estimate `|Gxy|/Gxx` is not biased by
//! it. These tests identify a flat plant of gain 2 through enough response
//! noise to bring the band to coherence about 0.92, then play the first rung.
//!
//! The identification runs 32 s so the estimate's own scatter (about 4% a line
//! at coherence 0.92 over 4 s) is small against the bias. With `sqrt(Gyy/Gxx)`
//! the band identified +0.365 dB high and the first play landed -0.359 dB low
//! on the trusted lines; with H1, -0.014 dB and -0.002 dB.

mod common;

use common::{field_like_reference, player, FS};
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_twr::grid::rfft_half;
use hertzforge_twr::schedule::GateFailPolicy;
use hertzforge_twr::service::config::TwrConfig;
use hertzforge_twr::{RunSchedule, TwrControl, TwrService, TwrState};

/// The plant's gain: the response reads 2 EU per drive volt.
const GAIN: f64 = 2.0;

/// Response noise, EU rms per sample, sized so the identification's band
/// reads coherence about 0.92.
const NOISE: f64 = 0.05;

/// A flat plant of gain [`GAIN`] with [`NOISE`] on the response, the
/// converters' delay, on a fixed seed.
fn noisy_flat_plant() -> SimBackend {
    SimConfig::new()
        .sample_rate_hz(FS)
        .resonances(Vec::new())
        .feedthrough(GAIN)
        .noise_level(NOISE)
        .transport_delay_samples(24)
        .shared_clock(true)
        .seed(0x71E5_1DE2_E001_0003)
        .build()
}

/// The built-in law at the defaults' floors (0.05 Tikhonov, 0.9 per-bin
/// coherence), a long identification, no back-off on the first drive, one
/// rung at 0 dB.
fn config() -> TwrConfig {
    let mut c = TwrConfig::for_reference(field_like_reference());
    c.prep.highpass_hz = Some(20.0);
    c.prep.taper_frac = Some(0.05);
    c.pad_pre = 512;
    c.pad_post = 1024;
    c.sysid.drive_rms = 0.05;
    c.sysid.duration_s = 32.0;
    c.sysid.nfft = 2048;
    c.sysid.f_lo_hz = 25.0;
    c.sysid.f_hi_hz = 1500.0;
    c.inverse.tikhonov_beta_floor = 0.05;
    c.inverse.coherence_floor = 0.9;
    c.law.initial_drive_backoff_db = 0.0;
    c.law.ref_floor_db = 50.0;
    c.law.f_lo_hz = 25.0;
    c.law.f_hi_hz = 1400.0;
    c.law.min_masked_energy_frac = 0.9;
    c.schedule.table_db = vec![0.0];
    c.schedule.gate_rms_error_pct = 10.0;
    c.schedule.max_iterations_per_level = 8;
    c.schedule.on_gate_fail = GateFailPolicy::Abort;
    c.run = RunSchedule::Once;
    c.control = Some(TwrControl::default());
    c
}

type Svc = TwrService<hertzforge_twr::BackendReferencePlayer<SimBackend>>;

/// Identify, proceed past the review, and play the first rung once.
fn first_play() -> Svc {
    let mut svc = TwrService::new(player(noisy_flat_plant()), config()).unwrap();
    assert_eq!(svc.run_to_completion(10).unwrap(), TwrState::Review);
    svc.proceed().unwrap();
    svc.advance().unwrap();
    svc
}

/// The mean over `[100, 1000]` Hz of a `(freq, value)` curve.
fn band_mean(curve: &[(f64, f64)]) -> f64 {
    let v: Vec<f64> = curve
        .iter()
        .filter(|(f, _)| (100.0..=1000.0).contains(f))
        .map(|&(_, m)| m)
        .collect();
    v.iter().sum::<f64>() / v.len() as f64
}

/// The least-squares gain of the achieved response on the target over the
/// trust mask's lines, `Re<conj(R) Y>/<|R|^2>`: the first drive puts nothing on
/// a line the mask holds, so only the trusted lines show the seed's gain, and
/// response noise, uncorrelated with the target, averages out of the cross
/// term.
fn response_gain_on_trusted_lines(svc: &Svc) -> f64 {
    let n = svc.grid().n;
    let r = rfft_half(&svc.target_time(), n);
    let y = rfft_half(svc.achieved_time(), n);
    let mask = svc.trust_mask();
    assert_eq!(svc.plays().len(), 1, "one play after the identification");
    let (mut cross, mut energy) = (0.0f64, 0.0f64);
    for ((&(r_re, r_im), &(y_re, y_im)), &(_, m)) in r.iter().zip(&y).zip(&mask) {
        if m > 0.5 {
            cross += r_re * y_re + r_im * y_im;
            energy += r_re * r_re + r_im * r_im;
        }
    }
    cross / energy
}

#[test]
fn response_noise_does_not_bias_the_identified_gain() {
    let svc = first_play();
    let coh = band_mean(&svc.coherence());
    let mag = band_mean(&svc.frf_mag());
    let err_db = 20.0 * (mag / GAIN).log10();
    eprintln!("band coherence {coh:.4}, |H| {mag:.4} ({err_db:+.3} dB from the plant)");
    assert!(
        (0.9..0.95).contains(&coh),
        "band coherence {coh:.4}: the case needs it over the floor and under 0.95"
    );
    assert!(
        err_db.abs() < 0.1,
        "|H| in band {mag:.4} is {err_db:+.3} dB from the plant's gain {GAIN}"
    );
}

#[test]
fn the_first_play_lands_the_response_on_the_reference_through_response_noise() {
    let svc = first_play();
    let g = response_gain_on_trusted_lines(&svc);
    let db = 20.0 * g.log10();
    eprintln!("first play: response on target gain {g:.4} ({db:+.3} dB)");
    assert!(
        db.abs() < 0.12,
        "the first play's response is {db:+.3} dB from the reference"
    );
}
