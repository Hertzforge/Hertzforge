//! The loopback test on the emulator, whose generator is told what to do. Each figure the
//! test gives has to be the one the emulator was given.

use hertzforge_hal_lanxi::loopback::{run, Report, Settings, LANXI_HARDWARE, LEVEL_LIMIT_V};
use hertzforge_hal_lanxi::{Dry, Emulator, EmulatorParams, Fault, GeneratorParams};
use std::sync::Arc;

const RATE: u32 = 16_384;

fn emulator(generator: GeneratorParams, edit: impl Fn(&mut EmulatorParams)) -> Emulator {
    let mut p = EmulatorParams {
        outputs: 1,
        generator: Some(generator),
        // Noise that is the same each time, about 20 microvolts.
        signal: Arc::new(|_, k, _| ((k * 7919 % 101) as f64 / 101.0 - 0.5) * 6e-5),
        ..EmulatorParams::default()
    };
    edit(&mut p);
    Emulator::start(p).unwrap()
}

fn settings(e: &Emulator) -> Settings {
    Settings {
        rate: RATE,
        starts: 2,
        steady_s: 3.0,
        ..Settings::new(e.addr())
    }
}

fn measured(generator: GeneratorParams) -> Report {
    let e = emulator(generator, |_| {});
    let r = run(&settings(&e), &mut |_| {}).unwrap();
    assert_eq!(e.state(), "Idle", "the module was not put back");
    r
}

/// Two at a time, since each waits for the signal to play.
fn both(generators: [GeneratorParams; 2]) -> [Report; 2] {
    generators
        .map(|g| std::thread::spawn(|| measured(g)))
        .map(|t| t.join().unwrap())
}

fn near(what: &serde_json::Value, wanted: f64, within: f64) {
    let v = what.as_f64().unwrap_or_else(|| panic!("no figure: {what}"));
    assert!(
        (v - wanted).abs() <= within,
        "{v}, not {wanted} +/- {within}"
    );
}

#[test]
fn a_generator_that_does_all_it_should_has_no_problems_and_the_right_figures() {
    let r = measured(GeneratorParams {
        full_scale_v: 8.0,
        delay: 40,
        ..GeneratorParams::default()
    });
    assert_eq!(r.problems, Vec::<String>::new());
    let f = &r.figures;
    near(&f["full_scale_v"], 8.0, 0.01);
    near(&f["level_v"], 0.5, 1e-9);
    near(&f["steady"]["ppm"], 0.0, 0.01);
    assert_eq!(f["steady"]["breaks"], 0);
    assert_eq!(f["inverted"], false);
    assert_eq!(f["emulated"], true);
    assert!(r.lines[0].starts_with("SIMULATED"), "{:?}", r.lines);
    for d in f["start_delay_samples"].as_array().unwrap() {
        // The rest is the time the command took and what had not been read yet.
        near(d, 40.0 + 600.0, 600.0);
    }
    near(&f["dry"]["quiet_after_samples"], 0.0, 4.0);
    near(&f["closed"]["quiet_after_samples"], 0.0, 4.0);
}

#[test]
fn an_output_that_is_upside_down_is_said_to_be() {
    let r = measured(GeneratorParams {
        full_scale_v: -10.0,
        ..GeneratorParams::default()
    });
    assert_eq!(r.figures["inverted"], true);
    near(&r.figures["full_scale_v"], 10.0, 0.01);
    assert!(
        r.problems[0].contains("negative voltage"),
        "{:?}",
        r.problems
    );
}

#[test]
fn a_late_stop_and_its_ramp_are_measured() {
    let late = GeneratorParams {
        stop_after: 4000,
        ramp: 2000,
        ..GeneratorParams::default()
    };
    let [at_once, late] = both([GeneratorParams::default(), late]);
    let stop = |r: &Report, n: usize, what: &str| r.figures["stops"][n][what].as_f64().unwrap();
    for n in 0..2 {
        let samples = stop(&late, n, "quiet_after_samples");
        // The last of the ramp is under what counts as quiet.
        assert!((5900.0..7200.0).contains(&samples), "{samples}");
        assert!(stop(&at_once, n, "quiet_after_samples") < 1200.0);
        // Faded out, or cut from full level. Where in its period the tone is cut is chance, so
        // what a cut always shows is the tone's own steepest step, 0.049 V.
        assert!(stop(&late, n, "largest_step_v") < 0.01);
        assert!(stop(&at_once, n, "largest_step_v") > 0.045);
    }
}

#[test]
fn an_output_that_goes_on_with_no_samples_is_a_problem_by_name() {
    let cases = [(Dry::Hold, true), (Dry::Repeat(1024), false)];
    let reports = both(cases.map(|(dry, _)| GeneratorParams {
        dry,
        ..GeneratorParams::default()
    }));
    for ((dry, mean_is_all), r) in cases.into_iter().zip(reports) {
        for name in ["dry", "closed"] {
            let end = &r.figures[name];
            assert!(end["quiet_after_samples"].is_null(), "{dry:?}: {end}");
            let mean = end["rest_mean_v"].as_f64().unwrap().abs();
            let rms = end["rest_rms_v"].as_f64().unwrap();
            assert!(rms > 0.03, "{dry:?}: {end}");
            assert_eq!(mean > 0.9 * rms, mean_is_all, "{dry:?}: {end}");
            assert!(r.problems.iter().any(|p| p.contains(&format!("({name})"))));
        }
    }
}

#[test]
fn a_clock_of_its_own_is_seen() {
    let r = measured(GeneratorParams {
        clock_ppm: 20.0,
        ..GeneratorParams::default()
    });
    // The emulator plays a sample twice or leaves one out, so over 3 s there is one.
    let ppm = r.figures["steady"]["ppm"].as_f64().unwrap();
    let breaks = r.figures["steady"]["breaks"].as_u64().unwrap();
    assert!(ppm.abs() > 5.0 || breaks > 0, "{:?}", r.figures["steady"]);
}

/// What is sent back for a look: every signal, and nothing that says where the module was.
#[test]
fn each_recording_is_kept_and_the_address_is_not() {
    let e = emulator(
        GeneratorParams {
            full_scale_v: -10.0,
            ..GeneratorParams::default()
        },
        |p| p.message_samples = 128,
    );
    let folder = std::env::temp_dir().join(format!("lanxi-loopback-{}", std::process::id()));
    std::fs::create_dir_all(&folder).unwrap();
    let set = Settings {
        recordings: Some(folder.clone()),
        ..settings(&e)
    };
    // The module calls the input clipped, a warning that names the input by its address.
    let r = run(&set, &mut |doing| {
        if doing.starts_with("Start 1") {
            e.inject(Fault::Quality(1, 2));
        }
    })
    .unwrap();
    let warned = |p: &String| p.contains("the module/ai1");
    assert!(r.problems.iter().any(warned), "{:?}", r.problems);
    let kept = std::fs::read_dir(&folder).unwrap().count();
    let starts = e.commands();
    let played = starts.iter().filter(|c| c.ends_with("generator/prepare"));
    assert_eq!(kept, played.count());
    let last = std::fs::read(folder.join(format!("signal-{kept:02}.f32"))).unwrap();
    let volts = last
        .chunks(4)
        .map(|b| f32::from_le_bytes([b[0], b[1], b[2], b[3]]));
    let peak = volts.fold(0f32, |m, v| m.max(v.abs()));
    assert!((peak - 0.5).abs() < 0.01, "{peak}");
    let all = format!("{} {:?} {:?}", r.figures, r.lines, r.problems);
    assert!(!all.contains("127.0.0.1"), "{all}");
    std::fs::remove_dir_all(&folder).unwrap();

    let gone = settings(&e);
    drop(e);
    let why = run(&gone, &mut |_| {}).unwrap_err();
    assert!(why.contains("no LAN-XI module answers"), "{why}");
    assert!(!why.contains("127.0.0.1"), "{why}");
}

/// The guard on the level: with the cable off nothing louder than the last of the finding
/// signals is ever sent, whatever the volts at full scale.
#[test]
fn with_the_cable_off_it_ends_and_says_where_to_look() {
    let e = emulator(
        GeneratorParams {
            wired_to: Some(2),
            ..GeneratorParams::default()
        },
        |_| {},
    );
    let why = run(&settings(&e), &mut |_| {}).unwrap_err();
    assert!(why.contains("Look at the cable"), "{why}");
    let sent = e.commands();
    let starts = sent.iter().filter(|c| c.ends_with("generator/start"));
    assert_eq!(starts.count(), 5);
    assert_eq!(sent.last().unwrap(), "PUT /rest/rec/close");
}

/// A module that plays the samples at twice their rate: something comes back, and it is not
/// what was sent. At 10 V full scale the fourth signal is the first over 20 mV.
#[test]
fn what_comes_back_and_is_not_the_signal_is_not_sent_louder() {
    let e = emulator(
        GeneratorParams {
            clock_ppm: 1e6,
            ..GeneratorParams::default()
        },
        |_| {},
    );
    let why = run(&settings(&e), &mut |_| {}).unwrap_err();
    assert!(why.contains("not the signal that was sent"), "{why}");
    let sent = e.commands();
    let starts = sent.iter().filter(|c| c.ends_with("generator/start"));
    assert_eq!(starts.count(), 4);
}

/// RED-MUTATION: take the check of what is read out of `pump`, and this reds.
#[test]
fn a_reading_over_the_limit_stops_the_output() {
    let e = emulator(
        GeneratorParams {
            full_scale_v: 2000.0,
            ..GeneratorParams::default()
        },
        |p| p.ranges = vec!["10 Vpeak".into(), "31.6 Vpeak".into()],
    );
    // The first signal is 0.2 V and the test's own is held to the level, so only a wrong
    // figure gets there. A signal from elsewhere stands in for one.
    let r = run(&settings(&e), &mut |_| {}).unwrap();
    near(&r.figures["full_scale_v"], 2000.0, 2.0);
    let loud = emulator(GeneratorParams::default(), |p| {
        p.signal = Arc::new(|_, k, _| if k > 40_000 { 2.0 } else { 0.0 })
    });
    let why = run(&settings(&loud), &mut |_| {}).unwrap_err();
    assert!(why.contains("the output was stopped"), "{why}");
    let sent = loud.commands();
    let at = |c: &str| sent.iter().rposition(|s| s.ends_with(c)).unwrap();
    assert!(at("generator/stop") > at("generator/start"), "{sent:?}");
}

#[test]
fn a_level_over_the_limit_and_a_rate_it_does_not_have_are_refused_before_anything_is_sent() {
    let e = emulator(GeneratorParams::default(), |_| {});
    for level_v in [LEVEL_LIMIT_V + 0.001, 0.0, -0.5, f64::NAN] {
        let set = Settings {
            level_v,
            ..settings(&e)
        };
        assert!(run(&set, &mut |_| {}).unwrap_err().contains("level"));
    }
    let set = Settings {
        rate: 8192,
        ..settings(&e)
    };
    assert!(run(&set, &mut |_| {}).unwrap_err().contains("rate"));
    assert_eq!(e.commands(), Vec::<String>::new());
}

/// Nothing is played on a module that is not emulated unless the build and the person
/// both say so. RED-MUTATION: drop either check, and this reds.
#[test]
fn a_real_module_plays_nothing_without_the_build_and_the_persons_word() {
    let e = emulator(GeneratorParams::default(), |p| {
        p.type_number = "3160".into()
    });
    let why = run(&settings(&e), &mut |_| {}).unwrap_err();
    let wanted = if LANXI_HARDWARE {
        "--only-the-cable"
    } else {
        "--features lanxi-hardware"
    };
    assert!(why.contains(wanted), "{why}");
    let set = Settings {
        only_the_cable: true,
        ..settings(&e)
    };
    assert_eq!(run(&set, &mut |_| {}).is_ok(), LANXI_HARDWARE);
    let played = e.commands().iter().any(|c| c.contains("generator"));
    assert_eq!(played, LANXI_HARDWARE);
}

#[test]
fn a_module_with_no_output_is_refused() {
    let e = emulator(GeneratorParams::default(), |p| p.outputs = 0);
    let why = run(&settings(&e), &mut |_| {}).unwrap_err();
    assert!(why.contains("0 outputs"), "{why}");
}

#[test]
fn held_for_a_meter_the_tone_plays_and_then_stops() {
    let e = emulator(GeneratorParams::default(), |_| {});
    let set = Settings {
        hold_s: Some(1.0),
        ..settings(&e)
    };
    let mut said = String::new();
    run(&set, &mut |s| said = s.to_string()).unwrap();
    assert!(said.contains("0.354 V RMS on a meter"), "{said}");
    assert!(e.commands().iter().any(|c| c.ends_with("generator/stop")));
}
