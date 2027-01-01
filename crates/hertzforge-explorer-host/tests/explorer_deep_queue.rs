//! sim-6: the fast walk on a station that states the NI chassis's output lookahead
//! (512 frames at 256-frame blocks, 12 800 Hz), where the drive written ahead of the
//! clock is what a survey point must be aligned past. Twelve clicks 1/6 octave apart,
//! 160 ms each, the level alternating 0.1 and 0.2 V pk at 240 dB/s: every point must
//! read its own click's level, not the click before, which is 6 dB away.
//!
//! And a sweep behind a queue of 1.1 s, a USB module's own, and behind a few
//! milliseconds: a resonance stands at its frequency whichever way the tone passed it.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_explorer_host::service::{ExplorerHostConfig, ExplorerHostService};
use hertzforge_explorer_host::slew::SlewLimits;
use hertzforge_explorer_host::step::{AmplitudeRamp, SweepDirection};
use hertzforge_explorer_host::{FrequencyPart, LevelPart};
use hertzforge_module_abi::StationClass;

const FS: f64 = 12_800.0;
const BLOCK: usize = 256;

fn table() -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut c = Channel::new(1);
    c.role = ChannelRole::Control;
    c.units = Units::AccelG;
    c.range_max = 10.0;
    t.channels.push(c);
    let mut d = Channel::new(2);
    d.role = ChannelRole::Drive;
    d.units = Units::VoltageV;
    t.channels.push(d);
    t
}

#[test]
fn explorer_sim_6_a_fast_walk_behind_the_chassis_queue_reads_each_clicks_own_level() {
    let plant = hertzforge_hal_sim::SimConfig::new()
        .sample_rate_hz(FS)
        .resonances(Vec::new())
        .feedthrough(1.0)
        .noise_level(0.0)
        .transport_delay_samples(0)
        .min_lookahead_frames(2 * BLOCK as u32)
        .build();
    let cfg = ExplorerHostConfig {
        fs_hz: FS,
        band_hz: (20.0, 2_000.0),
        start_hz: 300.0,
        max_drive_vpk: 0.5,
        slew: SlewLimits {
            freq_oct_per_s: 4.0,
            drive_db_per_s: 240.0,
        },
        ramp: AmplitudeRamp::default(),
        display_nfft: 4_096,
        ring_blocks: 16,
    };
    let mut svc =
        ExplorerHostService::new(cfg, table(), Box::new(plant), StationClass::HertzforgeSim)
            .unwrap()
            .with_block_frames(BLOCK);
    svc.arm().unwrap();
    svc.start().unwrap();
    let pass = |svc: &mut ExplorerHostService| {
        svc.run_batches(1).unwrap();
        svc.service_analysis()
    };
    svc.set_amplitude_vpk(0.1).unwrap();
    let mut st = pass(&mut svc);
    for _ in 0..40 {
        st = pass(&mut svc);
    }
    assert_eq!(
        st.pipeline_frames, 1024,
        "two lookaheads, no group delay stated"
    );

    // Four passes of 512 frames: 160 ms a click.
    let clicks: Vec<(f64, f64)> = (0..12)
        .map(|i| {
            let hz = 300.0 * 2f64.powf(i as f64 / 6.0);
            (hz, if i % 2 == 0 { 0.2 } else { 0.1 })
        })
        .collect();
    for (hz, vpk) in &clicks {
        svc.steer(Some(FrequencyPart::Hz(*hz)), Some(LevelPart::Vpk(*vpk)))
            .unwrap();
        for _ in 0..4 {
            pass(&mut svc);
        }
    }
    // A departure for the last click, then long enough for it to arrive.
    svc.steer(Some(FrequencyPart::Hz(1_900.0)), None).unwrap();
    for _ in 0..6 {
        pass(&mut svc);
    }
    let points = svc.survey_points().to_vec();
    for (hz, vpk) in &clicks {
        let (_, level) = points
            .iter()
            .copied()
            .find(|(f, _)| (f - hz).abs() < 1e-9)
            .unwrap_or_else(|| panic!("no point at {hz} Hz: {points:?}"));
        let level = f64::from(level);
        assert!(
            (level - vpk).abs() / vpk < 0.01,
            "{hz:.1} Hz read {level} where its click set {vpk}"
        );
    }
}

/// The survey of one sweep across a 200 Hz resonance, `lookahead` frames written ahead
/// twice over, at a rate a module's own clock gives.
fn survey_across_a_resonance(
    lookahead: u32,
    direction: SweepDirection,
    oct_per_min: f64,
) -> (usize, Vec<(f64, f32)>) {
    let fs = 16_383.495;
    let plant = hertzforge_hal_sim::SimConfig::new()
        .sample_rate_hz(fs)
        .resonances(vec![(200.0, 10.0)])
        .feedthrough(0.0)
        .noise_level(0.0)
        .transport_delay_samples(0)
        .min_lookahead_frames(lookahead)
        .build();
    let start_hz = match direction {
        SweepDirection::Up => 100.0,
        SweepDirection::Down => 400.0,
    };
    let cfg = ExplorerHostConfig {
        fs_hz: fs,
        band_hz: (100.0, 400.0),
        start_hz,
        max_drive_vpk: 0.5,
        slew: SlewLimits {
            freq_oct_per_s: 1.0,
            drive_db_per_s: 240.0,
        },
        ramp: AmplitudeRamp::default(),
        display_nfft: 4_096,
        ring_blocks: 16,
    };
    let mut svc =
        ExplorerHostService::new(cfg, table(), Box::new(plant), StationClass::HertzforgeSim)
            .unwrap()
            .with_block_frames(BLOCK);
    svc.arm().unwrap();
    svc.start().unwrap();
    let pass_s = 2.0 * BLOCK as f64 / fs;
    let run = |svc: &mut ExplorerHostService, seconds: f64| {
        for _ in 0..(seconds / pass_s).ceil() as usize {
            svc.run_batches(1).unwrap();
            svc.service_analysis();
        }
    };
    svc.set_amplitude_vpk(0.1).unwrap();
    run(&mut svc, 2.5);
    svc.start_sweep(direction, oct_per_min).unwrap();
    // Two octaves, and what is still on its way when the tone parks.
    run(&mut svc, 2.0 * 60.0 / oct_per_min + 2.5);
    let pipeline = svc.service_analysis().pipeline_frames;
    (pipeline, svc.survey_points().to_vec())
}

/// Where a survey peaks, between its points: they are some 2 % apart at the faster rate.
/// The top of the parabola through the highest point and its neighbors, over log
/// frequency.
fn peak_hz(survey: &[(f64, f32)]) -> f64 {
    let mut p = survey.to_vec();
    p.sort_by(|a, b| a.0.total_cmp(&b.0));
    let top = (0..p.len())
        .max_by(|&a, &b| p[a].1.total_cmp(&p[b].1))
        .expect("a survey");
    assert!(top > 0 && top + 1 < p.len(), "the peak is at an end: {p:?}");
    let x = |i: usize| p[i].0.ln();
    // Inverse square: a resonance is a parabola there, not only near its top.
    let y = |i: usize| f64::from(p[i].1).powi(-2);
    let (a, b, c) = (x(top - 1), x(top), x(top + 1));
    let (p1, p2) = (
        (b - a) * (y(top) - y(top + 1)),
        (b - c) * (y(top) - y(top - 1)),
    );
    (b - 0.5 * ((b - a) * p1 - (b - c) * p2) / (p1 - p2)).exp()
}

#[test]
fn explorer_a_resonance_stands_at_its_frequency_whichever_way_it_was_swept() {
    for (lookahead, delay_s) in [(9_011u32, 1.1), (33, 0.004)] {
        for direction in [SweepDirection::Up, SweepDirection::Down] {
            for oct_per_min in [12.0, 30.0] {
                let case = format!("{delay_s} s behind, {direction:?} at {oct_per_min} oct/min");
                let (pipeline, survey) =
                    survey_across_a_resonance(lookahead, direction, oct_per_min);
                assert_eq!(pipeline, 2 * lookahead as usize, "{case}");
                let hz = peak_hz(&survey);
                // A resonance being swept peaks late by twice the sweep rate over its
                // decay rate, whatever the queue: the structure's own, not the label's.
                let hz_per_s = 200.0 * std::f64::consts::LN_2 * oct_per_min / 60.0;
                let late = 2.0 * hz_per_s / (std::f64::consts::PI * 200.0 / 10.0);
                let want = match direction {
                    SweepDirection::Up => 200.0 + late,
                    SweepDirection::Down => 200.0 - late,
                };
                println!("{case}: the peak is at {hz:.2} Hz, {want:.2} Hz expected");
                assert!(
                    (hz / want - 1.0).abs() < 0.006,
                    "{case}: the resonance is drawn at {hz:.2} Hz, not {want:.2} Hz"
                );
            }
        }
    }
}
