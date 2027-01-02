//! The identification excites the article at its level under the floor's
//! reference whatever the article's gain: the level is a response level, and
//! the drive that reaches it is found by probing up from a small drive. Set
//! from the reference's g as if they were volts, a 100 g/V article (a bare
//! shaker armature on the bench reads 50 to 250 g/V) was identified 40 dB over
//! its level: about 13 g rms for a 0.8 g rms test.

mod common;
use common::*;
use hertzforge_hal_sim::SimConfig;
use hertzforge_mixed::{IdentPreview, MixedEventKind, MixedService};

/// A flat plant of `gain` g/V: no mode, the feedthrough alone.
fn flat_plant(gain: f64) -> Box<dyn hertzforge_hal::Backend> {
    Box::new(
        SimConfig::new()
            .sample_rate_hz(FS)
            .resonances(vec![])
            .feedthrough(gain)
            .noise_level(1e-4)
            .transport_delay_samples(DELAY)
            .shared_clock(true)
            .seed(0x4D49_5845)
            .build(),
    )
}

/// The drive the identification played, V rms, from its log.
fn identified_at(s: &MixedService) -> f64 {
    s.log()
        .events()
        .iter()
        .find_map(|e| match &e.kind {
            MixedEventKind::Note { text } if text.starts_with("identification at ") => text
                ["identification at ".len()..]
                .split(' ')
                .next()
                .and_then(|v| v.parse().ok()),
            _ => None,
        })
        .expect("the identification's note")
}

#[test]
fn the_identification_reaches_its_level_on_the_article_not_in_volts() {
    for gain in [100.0, 1.0, 0.2] {
        let c = config(vec![floor(0.01), tone("t1", fixed(250.0), 0.5)]);
        let grms = c
            .floor()
            .and_then(|f| f.breakpoints.grms_of_table().ok())
            .unwrap();
        let target = grms * 10f64.powf(c.identification.sysid_level_db / 20.0);
        let mut s = MixedService::new(
            c,
            table(),
            flat_plant(gain),
            hertzforge_module_abi::StationClass::HertzforgeSim,
            1,
            None,
        )
        .unwrap()
        .with_block_frames(BLOCK);
        s.arm().unwrap();
        s.run_sysid(0).unwrap();
        let v = identified_at(&s);
        let off = 20.0 * (gain * v / target).log10();
        eprintln!("{gain} g/V: identified at {v:.5} V rms, {off:+.2} dB on its level");
        assert!(
            off.abs() <= 2.0,
            "a {gain} g/V article was identified {off:+.1} dB off its level ({v} V rms)"
        );
    }
}

/// The identification is handed out while it is measured: more than one estimate
/// before the burst ends, each over more of the record, the last close to the plant,
/// and none from the level probes (they are not the identification).
#[test]
fn the_identification_is_handed_out_while_the_burst_plays() {
    use std::sync::{Arc, Mutex};
    let gain = 2.0;
    let c = config(vec![floor(0.01), tone("t1", fixed(250.0), 0.5)]);
    let mut s = MixedService::new(
        c,
        table(),
        flat_plant(gain),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    s.arm().unwrap();
    let seen: Arc<Mutex<Vec<hertzforge_mixed::MixedFrf>>> = Arc::default();
    let read: Arc<Mutex<Vec<f64>>> = Arc::default();
    let (into, samples) = (seen.clone(), read.clone());
    s.set_ident_preview(Box::new(move |p| match p {
        IdentPreview::Samples(controls) => samples.lock().unwrap().extend(&controls[0]),
        IdentPreview::Estimate(f) => into.lock().unwrap().push(f),
    }));
    s.run_sysid(0).unwrap();
    s.clear_ident_preview();
    // The control's samples come as they are read, the level steps before the burst too.
    let read = read.lock().unwrap();
    assert!(
        read.len() as f64 > s.sample_rate_hz(),
        "{} samples",
        read.len()
    );
    assert!(read.iter().any(|x| *x != 0.0));
    let seen = seen.lock().unwrap();
    assert!(
        seen.len() >= 2,
        "{} previews: the identification was not shown as it ran",
        seen.len()
    );
    let last = seen.last().unwrap();
    let fin = s.frf().unwrap();
    assert_eq!(
        last.lag_frames, fin.lag_frames,
        "the preview's lag is the identification's"
    );
    let in_band: Vec<f32> = last
        .h_mag2
        .iter()
        .zip(&fin.trusted)
        .filter(|(_, t)| **t)
        .map(|(h, _)| h.sqrt())
        .collect();
    assert!(!in_band.is_empty());
    let mean = in_band.iter().sum::<f32>() / in_band.len() as f32;
    assert!(
        (mean as f64 - gain).abs() < 0.1 * gain,
        "the last preview reads {mean} g/V on a {gain} g/V article"
    );
    assert!(
        last.band_coherence > 0.9,
        "the last preview's band coherence {}",
        last.band_coherence
    );
}
