//! The loopback test on the emulator, whose generator is told what to do. Each figure the
//! test gives has to be the one the emulator was given.

use hertzforge_hal_lanxi::loopback::{run, Report, Settings, LANXI_HARDWARE, LEVEL_LIMIT_V};
use hertzforge_hal_lanxi::{Cable, Dry, Emulator, EmulatorParams, Fault, GeneratorParams, Wire};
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

/// How many times the module started its outputs. A start is refused until the module has read
/// its samples, and is sent again, so the ones sent are more on a busy computer.
fn starts(e: &Emulator) -> usize {
    let obeyed = e.obeyed();
    let start = |c: &&String| c.ends_with("generator/start");
    obeyed.iter().filter(start).count()
}

/// The loudest an output was since it was last started, volts.
fn peak(e: &Emulator, output: u32) -> f32 {
    let out = e.output_of(output);
    out.iter().fold(0f32, |m, v| m.max(v.abs()))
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

/// An output that begins 110 ms after its command is measured, at the lowest rate too.
/// RED-MUTATION: find the level with a quarter second of tone at every rate, and this reds.
#[test]
fn an_output_that_starts_late_is_measured_all_the_same() {
    let r = measured(GeneratorParams {
        delay: 1800,
        ..GeneratorParams::default()
    });
    assert_eq!(r.problems, Vec::<String>::new());
    near(&r.figures["full_scale_v"], 10.0, 0.01);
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
    let reading = r.checks.iter().find(|c| c.problems.iter().any(warned));
    assert_eq!(reading.unwrap().what, "The modules reported nothing wrong");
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
    assert_eq!(starts(&e), 5);
    assert_eq!(e.commands().last().unwrap(), "PUT /rest/rec/close");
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
    assert_eq!(starts(&e), 4);
    let peak = peak(&e, 1);
    assert!((peak - 0.05).abs() < 1e-4, "{peak}");
}

/// The module refuses the first start, as one that has not read its samples does. The same
/// signal is started again, once, and the test goes no further up for it.
/// RED-MUTATION: give up at the first refusal in `told`, and this reds.
#[test]
fn a_start_that_is_refused_is_sent_again_and_is_no_louder() {
    let e = emulator(
        GeneratorParams {
            clock_ppm: 1e6,
            ..GeneratorParams::default()
        },
        |_| {},
    );
    e.inject(Fault::Refuse("generator/start"));
    let why = run(&settings(&e), &mut |_| {}).unwrap_err();
    assert!(why.contains("not the signal that was sent"), "{why}");
    let sent = e.commands();
    let count = |what: &str| sent.iter().filter(|c| c.ends_with(what)).count();
    assert!(count("generator/start") > 4, "{sent:?}");
    assert_eq!(count("generator/prepare"), 4);
    assert_eq!(starts(&e), 4);
    let peak = peak(&e, 1);
    assert!((peak - 0.05).abs() < 1e-4, "{peak}");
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
    let r = run(&set, &mut |s| said = s.to_string()).unwrap();
    assert!(said.contains("0.354 V RMS on a meter"), "{said}");
    // Nothing was judged, which is not a pass.
    assert!(!r.passed());
    assert!(r.summary().starts_with("RESULT: NOTHING WAS JUDGED"));
    assert!(e.commands().iter().any(|c| c.ends_with("generator/stop")));
}

// ---------------------------------------------------------------- several outputs

/// Two outputs of one module on its inputs 1 and 2, which is what the emulator's own wiring
/// does.
fn two(generator: GeneratorParams) -> Emulator {
    emulator(generator, |p| p.outputs = 2)
}

fn two_settings(e: &Emulator) -> Settings {
    Settings {
        modules: vec![e.addr()],
        cables: Settings::two_outputs(e.addr()).cables,
        inputs: Settings::two_outputs(e.addr()).inputs,
        ..settings(e)
    }
}

/// A change to the cables.
type Edit = fn(&mut Vec<Cable>);

/// Two modules on one wire, outputs 1 and 2 of each on inputs 1 and 2 of the other. `edit`
/// changes the cables, which come in the order of the test's own.
fn crossed(
    generators: [GeneratorParams; 2],
    edit: impl Fn(&mut Vec<Cable>),
) -> ([Emulator; 2], Settings) {
    let (modules, set, _) = crossed_on(generators, edit, |_, _| {});
    (modules, set)
}

fn crossed_on(
    generators: [GeneratorParams; 2],
    edit: impl Fn(&mut Vec<Cable>),
    module: impl Fn(usize, &mut EmulatorParams),
) -> ([Emulator; 2], Settings, Wire) {
    let wire = Wire::default();
    let mut generators = generators.into_iter().enumerate();
    let modules = [(); 2].map(|()| {
        let (n, g) = generators.next().unwrap();
        let g = GeneratorParams {
            wired_to: None,
            ..g
        };
        emulator(g, |p| {
            p.outputs = 2;
            p.wire = wire.clone();
            module(n, p);
        })
    });
    let set = Settings::crossed(modules[0].addr(), modules[1].addr());
    let at = |(module, number): (usize, u32)| (modules[module].addr(), number);
    let one = |c: &hertzforge_hal_lanxi::loopback::Cable| Cable {
        from: at(c.output),
        to: at(c.input),
        gain: 1.0,
        delay: 0.0,
    };
    let mut cables = set.cables.iter().map(one).collect();
    edit(&mut cables);
    wire.connect(cables);
    let set = Settings {
        rate: RATE,
        starts: 2,
        steady_s: 3.0,
        ..set
    };
    (modules, set, wire)
}

fn list(what: &serde_json::Value) -> Vec<f64> {
    let all = what.as_array().unwrap_or_else(|| panic!("no list: {what}"));
    all.iter().map(|v| v.as_f64().unwrap()).collect()
}

#[test]
fn two_outputs_that_do_all_they_should_are_measured_one_by_one_and_together() {
    let e = two(GeneratorParams {
        full_scale_v: 8.0,
        ..GeneratorParams::default()
    });
    let r = run(&two_settings(&e), &mut |_| {}).unwrap();
    assert_eq!(r.problems, Vec::<String>::new());
    assert_eq!(e.state(), "Idle", "the module was not put back");
    for (n, f) in r.figures["outputs"].as_array().unwrap().iter().enumerate() {
        assert_eq!(f["output"]["number"], n + 1);
        assert_eq!(f["input"]["number"], n + 1);
        near(&f["full_scale_v"], 8.0, 0.01);
        assert_eq!(f["steady"]["breaks"], 0);
        near(&f["dry"]["quiet_after_samples"], 0.0, 4.0);
        near(&f["closed"]["quiet_after_samples"], 0.0, 4.0);
        assert_eq!(f["stops"].as_array().unwrap().len(), 2);
    }
    let together = &r.figures["together"];
    for start in together["after_the_first_samples"].as_array().unwrap() {
        assert!(list(start).iter().all(|v| v.abs() < 0.01), "{start}");
    }
    assert!(list(&together["moved_samples"]).iter().all(|v| *v < 0.01));
    // One command started both, and nothing was sent to begin a set.
    let sent = e.commands();
    assert!(!sent.iter().any(|c| c.ends_with("rec/apply")), "{sent:?}");
}

/// RED-MUTATION: report the first output's place for every one, and this reds.
#[test]
fn an_output_that_starts_later_than_the_other_is_timed_and_is_a_problem() {
    let e = two(GeneratorParams {
        apart: 3,
        ..GeneratorParams::default()
    });
    let r = run(&two_settings(&e), &mut |_| {}).unwrap();
    for start in r.figures["together"]["after_the_first_samples"]
        .as_array()
        .unwrap()
    {
        near(&start[1], 3.0, 0.01);
    }
    let said = |n: usize| r.problems[n].contains("output 2 came back +3.00 samples after output 1");
    assert_eq!(r.problems.len(), 2, "{:?}", r.problems);
    assert!(said(0) && said(1), "{:?}", r.problems);
}

#[test]
fn what_one_output_adds_to_the_other_input_is_measured() {
    let e = two(GeneratorParams {
        cross: 0.05,
        ..GeneratorParams::default()
    });
    let r = run(&two_settings(&e), &mut |_| {}).unwrap();
    let cross = r.figures["together"]["cross"].as_array().unwrap();
    assert_eq!(cross.len(), 2);
    for c in cross {
        assert_ne!(c["output"]["number"], c["input"]["number"]);
        near(&c["part"], 0.05, 0.001);
    }
    assert!(
        r.problems[0].contains("input 1 hears 5.0 % of output 2"),
        "{:?}",
        r.problems
    );
}

#[test]
fn two_chassis_with_crossed_cables_are_measured_from_one_start_command() {
    let (modules, set, wire) = crossed_on(
        [6.0, 9.0].map(|full_scale_v| GeneratorParams {
            full_scale_v,
            ..GeneratorParams::default()
        }),
        |_| {},
        |_, _| {},
    );
    let folder = std::env::temp_dir().join(format!("lanxi-crossed-{}", std::process::id()));
    std::fs::create_dir_all(&folder).unwrap();
    let set = Settings {
        recordings: Some(folder.clone()),
        ..set
    };
    let r = run(&set, &mut |_| {}).unwrap();
    // A sample of each input and then the next, in the order the report gives.
    let bytes = std::fs::read(folder.join("signal-05.f32")).unwrap();
    std::fs::remove_dir_all(&folder).unwrap();
    let mut peaks = [0f32; 8];
    for (k, b) in bytes.chunks(4).enumerate() {
        let v = f32::from_le_bytes([b[0], b[1], b[2], b[3]]);
        peaks[k % 8] = peaks[k % 8].max(v.abs());
    }
    let recorded = r.figures["recorded"].as_array().unwrap();
    for (peak, i) in peaks.iter().zip(recorded) {
        let wired = i["number"].as_i64().unwrap() < 3;
        assert_eq!(*peak > 0.45, wired, "{peaks:?}");
    }
    assert_eq!(r.problems, Vec::<String>::new());
    let outputs = r.figures["outputs"].as_array().unwrap();
    assert_eq!(outputs.len(), 4);
    for (f, (from, to, volts)) in outputs.iter().zip([
        ((1, 1), (2, 1), 6.0),
        ((1, 2), (2, 2), 6.0),
        ((2, 1), (1, 1), 9.0),
        ((2, 2), (1, 2), 9.0),
    ]) {
        let at =
            |p: &serde_json::Value| (p["module"].as_i64().unwrap(), p["number"].as_i64().unwrap());
        assert_eq!((at(&f["output"]), at(&f["input"])), (from, to));
        near(&f["full_scale_v"], volts, 0.01);
    }
    for start in r.figures["together"]["after_the_first_samples"]
        .as_array()
        .unwrap()
    {
        assert!(list(start).iter().all(|v| v.abs() < 0.01), "{start}");
    }
    // Four outputs, each at the seven inputs it is not wired to.
    let cross = r.figures["together"]["cross"].as_array().unwrap();
    assert_eq!(cross.len(), 28);
    let all = format!("{} {:?}", r.figures, r.lines);
    assert!(!all.contains("127.0.0.1"), "{all}");
    assert!(r.lines[0].starts_with("SIMULATED"), "{:?}", r.lines);
    // The slave is told to start before the master, and only the master begins them.
    let on_the_wire: Vec<_> = wire
        .obeyed()
        .into_iter()
        .filter(|(_, c)| c.ends_with("generator/start") || c.ends_with("rec/apply"))
        .collect();
    for (k, (from, command)) in on_the_wire.iter().enumerate() {
        let (module, wanted) = [(1, "start"), (0, "start"), (0, "apply")][k % 3];
        assert_eq!(*from, modules[module].addr(), "{k}: {command}");
        assert!(command.ends_with(wanted), "{k}: {command}");
    }
    let [master, slave] = &modules;
    let count = |e: &Emulator, c: &str| e.commands().iter().filter(|s| s.ends_with(c)).count();
    let plays = count(master, "generator/prepare");
    assert_eq!(count(master, "rec/apply"), plays);
    assert_eq!(count(slave, "rec/apply"), 0);
    for e in &modules {
        assert_eq!(starts(e), plays);
        assert_eq!(e.state(), "Idle", "a module was not put back");
    }
}

/// The clocks of the modules are half a sample apart and the outputs of the second start two
/// samples late: what is read is the two together, and the report says it cannot tell them
/// apart. The outputs of one module are still seen to be together.
#[test]
fn a_difference_between_two_chassis_is_measured_and_is_a_problem() {
    let late = GeneratorParams {
        delay: 42,
        ..GeneratorParams::default()
    };
    let (_modules, set) = crossed([GeneratorParams::default(), late], |cables| {
        cables.iter_mut().for_each(|c| c.delay = 1.0);
        cables[2].delay = 1.5;
        cables[3].delay = 1.5;
    });
    let r = run(&set, &mut |_| {}).unwrap();
    for start in r.figures["together"]["after_the_first_samples"]
        .as_array()
        .unwrap()
    {
        for (at, wanted) in list(start).iter().zip([0.0, 0.0, 2.5, 2.5]) {
            assert!((at - wanted).abs() < 0.02, "{start}");
        }
    }
    let apart = |p: &&String| p.contains("did not start on the same sample");
    assert_eq!(r.problems.iter().filter(apart).count(), 4);
    assert!(!r
        .problems
        .iter()
        .any(|p| p.contains("output 2 of module 1")));
    assert!(r
        .lines
        .iter()
        .any(|l| l.contains("cannot tell the two apart")));
}

/// Neither module's clock is in step: over the long tone their outputs part.
#[test]
fn two_chassis_whose_outputs_drift_apart_are_a_problem() {
    let fast = GeneratorParams {
        clock_ppm: 60.0,
        ..GeneratorParams::default()
    };
    let (_modules, set) = crossed([GeneratorParams::default(), fast], |_| {});
    let r = run(&set, &mut |_| {}).unwrap();
    let moved = list(&r.figures["together"]["moved_samples"]);
    // 60 parts per million of 3 s is 2.9 samples.
    assert!(
        moved[1] < 0.01 && moved[2] > 1.5 && moved[3] > 1.5,
        "{moved:?}"
    );
    let parted = |p: &&String| p.contains("did not stay together");
    assert_eq!(
        r.problems.iter().filter(parted).count(),
        2,
        "{:?}",
        r.problems
    );
}

/// Cables in each other's place, and one on an input that should have none. Both are named,
/// and end the test at the first level that reads them.
/// RED-MUTATION: take the look at the other inputs out of `find_levels`, and this reds.
#[test]
fn a_cable_in_the_wrong_place_is_named_and_nothing_louder_is_sent() {
    let swapped = |cables: &mut Vec<Cable>| {
        let to = cables[0].to;
        cables[0].to = cables[1].to;
        cables[1].to = to;
    };
    let spare = |cables: &mut Vec<Cable>| cables[2].to.1 = 4;
    let cases: [(Edit, &str); 2] = [
        (
            swapped,
            "the signal of output 1 of module 1 came back at input 2 of module 2 and not at \
             input 1 of module 2",
        ),
        (
            spare,
            "the signal of output 1 of module 2 came back at input 4 of module 1 and not at \
             input 1 of module 1",
        ),
    ];
    for (edit, wanted) in cases {
        let default = GeneratorParams::default;
        let (modules, set) = crossed([default(), default()], edit);
        let why = run(&set, &mut |_| {}).unwrap_err();
        assert!(why.contains(wanted), "{why}");
        // At 10 V full scale the first signal is 1 mV, and is read.
        assert_eq!(modules.each_ref().map(starts), [1, 1]);
    }
}

/// With one cable off, the outputs that are read back stay at the level they were read at,
/// and the one that is not goes no higher than the last of the finding signals.
#[test]
fn one_cable_off_is_named_and_the_others_get_no_louder() {
    let (modules, set) = crossed(
        [GeneratorParams::default(), GeneratorParams::default()],
        |cables| {
            cables.remove(3);
        },
    );
    let why = run(&set, &mut |_| {}).unwrap_err();
    assert!(
        why.contains("Look at the cable from output 2 of module 2 to input 2 of module 1."),
        "{why}"
    );
    let [first, second] = &modules;
    for quiet in [peak(first, 1), peak(first, 2), peak(second, 1)] {
        assert!((quiet - 0.001).abs() < 1e-4, "{quiet}");
    }
    assert!((peak(second, 2) - 0.2).abs() < 1e-3);
}

/// What a signal from elsewhere does on input 3 of the second module, which has nothing wired
/// to it, from a while after the inputs were found to be quiet.
fn stray(volts: f64) -> ([Emulator; 2], String) {
    let default = GeneratorParams::default;
    let (modules, set, _wire) = crossed_on(
        [default(), default()],
        |_| {},
        |n, p| {
            if n == 1 {
                p.signal = Arc::new(move |i, k, _| if i == 3 && k > 40_000 { volts } else { 0.0 });
            }
        },
    );
    let why = run(&set, &mut |_| {}).unwrap_err();
    (modules, why)
}

/// RED-MUTATION: stop only the module whose input is too loud, and this reds.
#[test]
fn a_reading_over_the_limit_at_one_input_stops_the_outputs_of_every_module() {
    let (modules, why) = stray(2.0);
    assert!(why.contains("input 3 of module 2 read 2.00 V"), "{why}");
    assert!(why.contains("every output was stopped"), "{why}");
    for e in &modules {
        let sent = e.commands();
        let last = |c: &str| sent.iter().rposition(|s| s.ends_with(c)).unwrap();
        assert!(last("generator/stop") > last("generator/start"), "{sent:?}");
    }
}

/// RED-MUTATION: look only at the inputs with a cable in `find_levels`, and this reds.
#[test]
fn a_signal_on_an_input_with_no_cable_ends_the_test_before_it_is_louder() {
    let (modules, why) = stray(0.03);
    assert!(
        why.contains("input 3 of module 2 read 0.030 V and has no output wired to it"),
        "{why}"
    );
    assert_eq!(starts(&modules[0]), 1);
}

/// One module gone in the middle of the tone: the other is still told to stop.
/// RED-MUTATION: end `Bench::stop` at the first module that fails, and this reds.
#[test]
fn a_module_that_is_lost_does_not_keep_the_other_from_being_stopped() {
    for lost in 0..2 {
        let default = GeneratorParams::default;
        let (modules, set) = crossed([default(), default()], |_| {});
        let why = run(&set, &mut |doing| {
            if doing.starts_with("Start 1") {
                modules[lost].inject(Fault::DropStream(1));
                modules[lost].inject(Fault::Refuse("generator/stop"));
            }
        })
        .unwrap_err();
        assert!(why.contains(&format!("module {}", lost + 1)), "{why}");
        let other = &modules[1 - lost];
        let sent = other.commands();
        let last = |c: &str| sent.iter().rposition(|s| s.ends_with(c)).unwrap();
        assert!(
            last("generator/stop") > last("generator/prepare"),
            "{sent:?}"
        );
    }
}

/// Every module has to be one the test may play on. RED-MUTATION: look at the first only.
#[test]
fn a_real_module_beside_an_emulated_one_plays_nothing_either() {
    let wire = Wire::default();
    let module = |kind: &str| {
        emulator(GeneratorParams::default(), |p| {
            p.outputs = 2;
            p.wire = wire.clone();
            p.type_number = kind.into();
        })
    };
    let modules = [module("EMULATED"), module("3160")];
    let set = Settings {
        rate: RATE,
        ..Settings::crossed(modules[0].addr(), modules[1].addr())
    };
    let why = run(&set, &mut |_| {}).unwrap_err();
    let wanted = if LANXI_HARDWARE {
        "--only-the-cable"
    } else {
        "--features lanxi-hardware"
    };
    assert!(why.contains(wanted), "{why}");
    for e in &modules {
        assert!(!e.commands().iter().any(|c| c.contains("generator")));
    }
}

#[test]
fn held_for_a_meter_every_output_plays_and_then_stops() {
    let (modules, set) = crossed(
        [GeneratorParams::default(), GeneratorParams::default()],
        |_| {},
    );
    let set = Settings {
        hold_s: Some(1.0),
        ..set
    };
    let mut said = String::new();
    run(&set, &mut |s| said = s.to_string()).unwrap();
    for name in ["output 1 of module 1", "output 2 of module 2"] {
        assert!(
            said.contains(&format!("0.354 V RMS on a meter on {name}")),
            "{said}"
        );
    }
    for e in &modules {
        assert!(e.commands().iter().any(|c| c.ends_with("generator/stop")));
    }
}

/// The command itself, on emulated modules, and what it refuses before it does anything.
#[test]
fn the_command_runs_each_wiring_and_refuses_options_of_another() {
    let command = |args: &str, keep: bool| {
        let folder = std::env::temp_dir().join(format!(
            "lanxi-command-{}-{}",
            std::process::id(),
            args.len()
        ));
        let out = std::process::Command::new(env!("CARGO_BIN_EXE_lanxi-loopback"))
            .args(args.split(' '))
            .args(["--rate", "16384", "--steady", "1"])
            .args(if args.contains("--starts") {
                &[][..]
            } else {
                &["--starts", "1"]
            })
            .args(if keep {
                vec!["--folder".into(), folder.clone()]
            } else {
                vec![]
            })
            .output()
            .unwrap();
        let report = std::fs::read_to_string(folder.join("report.json"));
        let _ = std::fs::remove_dir_all(&folder);
        (
            out.status.code(),
            String::from_utf8_lossy(&[out.stdout, out.stderr].concat()).into_owned(),
            report.ok(),
        )
    };
    std::thread::scope(|s| {
        for (args, outputs) in [("--emulate --two-outputs", 2), ("--emulate --crossed", 4)] {
            s.spawn(move || {
                let (code, said, report) = command(args, outputs == 4);
                assert_eq!(code, Some(0), "{args}: {said}");
                let copied = said.split("copy from here").nth(1).unwrap();
                assert!(copied.contains("RESULT: PASSED"), "{said}");
                // No folder is written unless one is asked for.
                assert_eq!(report.is_some(), outputs == 4);
                assert_eq!(said.contains("Written to"), outputs == 4);
                let Some(report) = report else { return };
                let report: serde_json::Value = serde_json::from_str(&report).unwrap();
                assert_eq!(report["outputs"].as_array().unwrap().len(), outputs);
            });
        }
    });
    for (args, wanted) in [
        (
            "--emulate --two-outputs --output 2",
            "for the test of one output",
        ),
        ("--emulate --domain 3", "are for --crossed"),
        (
            "--emulate --crossed --domain 128",
            "the PTP domain is 0 to 127",
        ),
        ("--emulate --crossed --two-outputs", "two different tests"),
        ("--crossed 192.0.2.1", "give two addresses"),
        ("192.0.2.1 192.0.2.2", "give an address"),
        ("--crossed 192.0.2.1 192.0.2.1", "one address between them"),
        ("--emulate --starts 0", "at least once"),
    ] {
        let (code, said, report) = command(args, false);
        assert_ne!(code, Some(0), "{args}");
        assert!(said.contains(wanted), "{args}: {said}");
        assert!(report.is_none(), "{args}");
    }
}

/// What is passed on by hand: one word for the whole, a line for each check and no address.
/// RED-MUTATION: leave a problem out of its check, or call a result with one a pass, and this
/// reds.
#[test]
fn the_summary_says_pass_or_fail_for_each_check_and_fails_with_any() {
    let good = two(GeneratorParams::default());
    let bad = two(GeneratorParams {
        full_scale_v: -10.0,
        apart: 2,
        cross: 0.05,
        dry: Dry::Hold,
        ..GeneratorParams::default()
    });
    let [good, bad] = [&good, &bad].map(|e| run(&two_settings(e), &mut |_| {}).unwrap());
    let said = good.summary();
    assert!(
        good.passed() && said.starts_with("RESULT: PASSED\nSIMULATED"),
        "{said}"
    );
    assert_eq!(said.matches("  pass  ").count(), 10, "{said}");
    assert!(!said.contains("FAIL"), "{said}");
    let together = "Samples from output 1 to output 2, by start: +0.000, +0.000. Moved 0.000.";
    assert!(said.contains(together), "{said}");
    // Read from a signal of a millivolt, so its last digits are not the same every time.
    for output in ["Output 1. Full scale ", "Output 2. Full scale "] {
        let volts = said.split(output).nth(1).and_then(|s| s.split(' ').next());
        let volts: f64 = volts.unwrap().parse().unwrap();
        assert!((volts - 10.0).abs() < 0.01, "{output}: {said}");
    }

    let said = bad.summary();
    assert!(
        !bad.passed() && said.starts_with("RESULT: FAILED"),
        "{said}"
    );
    let failed: Vec<&str> = bad
        .checks
        .iter()
        .filter(|c| !c.problems.is_empty())
        .map(|c| c.what.as_str())
        .collect();
    assert_eq!(
        failed,
        [
            "A positive sample is a positive voltage",
            "Every output went to zero when its samples ended",
            "Every output went to zero when its connection was closed",
            "The outputs started on the same sample every time",
            "No input heard an output that is not wired to it",
        ]
    );
    assert_eq!(said.matches("  FAIL  ").count(), 5, "{said}");
    assert!(said.contains("no samples NEVER, closed NEVER"), "{said}");
    // Every problem is under a check, so none is left unsaid.
    let under: usize = bad.checks.iter().map(|c| c.problems.len()).sum();
    assert_eq!(under, bad.problems.len());
    assert!(bad.problems.iter().all(|p| said.contains(p.as_str())));
    assert!(!said.contains("127.0.0.1"), "{said}");
}
