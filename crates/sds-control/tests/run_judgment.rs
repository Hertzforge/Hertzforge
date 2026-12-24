//! The judgment of a finished run against its pass conditions (docs/series.md, "Judging a
//! Run"): each condition from what a record says, then the records themselves, those of
//! `schema/golden/runs` and made-up ones whose answer is known.

use sds_control::judgment::facts::read;
use sds_control::judgment::{judge, not_judged, seal, Alarms, Facts, Limit, Share, Terms, RECIPE};
use sds_control::sequence::{judge_recipe_verdict, ConfirmStep};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};

// ---- the conditions ------------------------------------------------------------------------

fn share(label: &str, within: u64) -> Share {
    Share {
        label: label.into(),
        channel: Some(1),
        judged: 200,
        within,
    }
}

/// A MIMO Random run that met everything.
fn good() -> Facts {
    Facts {
        module: "mimo_random".into(),
        run_uid: "r1".into(),
        reason: "completed".into(),
        message: "done".into(),
        full_level_s: Some(61.5),
        scheduled_s: Some(60.0),
        controls: vec![share("1Z", 200), share("2Z", 200)],
        judged_on: "the last loop at full level".into(),
        stretches: Ok(vec![100.0; 40]),
        stretch: "one control loop".into(),
        limits: vec![Limit {
            label: "Mast".into(),
            channel: 7,
            over_db: Ok(-2.0),
        }],
        alarms: Ok(Alarms {
            at_level: 0,
            before: 0,
            ..Alarms::default()
        }),
    }
}

fn asks(p: Value) -> Map<String, Value> {
    p.as_object().unwrap().clone()
}

fn all() -> Value {
    json!({"lines_percent": 95, "time_percent": 90, "full_level_s": 60, "limit_over_db": 1,
           "alarms": "none"})
}

fn says(f: &Facts, p: Value) -> Value {
    let p = asks(p);
    judge(f, &Terms::read(&p).unwrap(), &p)
}

/// The result of one condition, on the first gauge that has it.
fn result<'a>(v: &'a Value, criterion: &str) -> &'a str {
    v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .find(|c| c["criterion"] == criterion)
        .map_or("not asked", |c| c["result"].as_str().unwrap())
}

const DONE: &str = "run completed";
const TIME: &str = "time at full level";
const LINES: &str = "control inside tolerance";
const SHARE: &str = "control inside tolerance over time";
const LIMIT: &str = "limit gauge inside its limit";
const ALARM: &str = "no alarm at full level";

/// `change` made to a good run gives `criterion` the result `wanted`, and the run `verdict`.
fn case(change: impl Fn(&mut Facts), p: Value, criterion: &str, wanted: &str, verdict: &str) {
    let mut f = good();
    change(&mut f);
    let v = says(&f, p);
    assert_eq!(result(&v, criterion), wanted, "{v:#}");
    assert_eq!(v["verdict"], verdict, "{v:#}");
}

#[test]
fn a_run_that_met_every_condition_passes() {
    let v = says(&good(), all());
    assert_eq!(v["verdict"], "pass");
    assert_eq!(
        v["counts"],
        json!({"passed": 7, "failed": 0, "not_judged": 0})
    );
    assert_eq!(v["not_asked"], json!([]));
}

#[test]
fn what_was_not_asked_is_named_and_not_passed() {
    let v = says(&good(), json!({}));
    assert_eq!(v["verdict"], "pass");
    assert_eq!(
        v["not_asked"],
        json!(["the share of time inside tolerance", "alarms"])
    );
    assert_eq!(result(&v, SHARE), "not asked");
    assert_eq!(result(&v, ALARM), "not asked");
}

#[test]
fn a_run_that_was_stopped_or_aborted_fails() {
    for reason in ["stop", "abort", "protection", "safe_stop", "fault", "other"] {
        case(
            |f| f.reason = reason.into(),
            json!({}),
            DONE,
            "fail",
            "fail",
        );
    }
}

#[test]
fn time_short_of_what_was_asked_fails() {
    case(
        |f| f.full_level_s = Some(59.9),
        json!({}),
        TIME,
        "fail",
        "fail",
    );
}

#[test]
fn time_is_the_schedules_when_the_test_states_none() {
    case(
        |f| f.scheduled_s = Some(62.0),
        json!({}),
        TIME,
        "fail",
        "fail",
    );
    let stated = json!({"full_level_s": 61});
    case(|f| f.scheduled_s = Some(62.0), stated, TIME, "pass", "pass");
}

#[test]
fn exactly_the_time_asked_passes() {
    case(
        |f| f.full_level_s = Some(60.0),
        json!({}),
        TIME,
        "pass",
        "pass",
    );
}

#[test]
fn a_run_that_never_reached_full_level_fails_its_time() {
    case(|f| f.full_level_s = None, json!({}), TIME, "fail", "fail");
}

#[test]
fn no_time_asked_anywhere_is_not_judged() {
    for none in [None, Some(0.0)] {
        case(
            |f| f.scheduled_s = none,
            json!({}),
            TIME,
            "not_judged",
            "not_judged",
        );
    }
}

#[test]
fn every_line_must_be_inside_unless_a_share_is_stated() {
    let one_out = |f: &mut Facts| f.controls[1] = share("2Z", 199);
    case(one_out, json!({}), "none", "not asked", "fail");
    case(one_out, json!({"lines_percent": 99}), LINES, "pass", "pass");
}

#[test]
fn exactly_the_share_of_lines_passes_and_one_line_fewer_fails() {
    let p = json!({"lines_percent": 95});
    case(
        |f| f.controls[0] = share("1Z", 190),
        p.clone(),
        LINES,
        "pass",
        "pass",
    );
    case(
        |f| f.controls[0] = share("1Z", 189),
        p,
        LINES,
        "fail",
        "fail",
    );
}

#[test]
fn each_control_is_judged_by_itself() {
    let mut f = good();
    f.controls[1] = share("2Z", 100);
    let v = says(&f, json!({"lines_percent": 75}));
    let made: Vec<_> = v["checks"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["criterion"] == LINES)
        .map(|c| (c["label"].as_str().unwrap(), c["result"].as_str().unwrap()))
        .collect();
    assert_eq!(made, [("1Z", "pass"), ("2Z", "fail")]);
    assert_eq!(v["verdict"], "fail", "an average of the two would pass");
}

#[test]
fn a_run_with_no_control_judged_is_not_judged() {
    case(
        |f| f.controls.clear(),
        json!({}),
        LINES,
        "not_judged",
        "not_judged",
    );
    let empty = |f: &mut Facts| f.controls[0].judged = 0;
    case(empty, json!({}), LINES, "not_judged", "not_judged");
}

#[test]
fn the_share_of_time_counts_the_stretches_with_enough_lines_inside() {
    let p = json!({"lines_percent": 95, "time_percent": 90});
    let out = |n: usize| {
        move |f: &mut Facts| {
            let mut s = vec![95.0; 40 - n];
            s.extend(vec![94.9; n]);
            f.stretches = Ok(s);
        }
    };
    case(out(4), p.clone(), SHARE, "pass", "pass");
    case(out(5), p, SHARE, "fail", "fail");
}

#[test]
fn a_share_of_time_the_record_cannot_show_is_not_judged() {
    let p = json!({"time_percent": 90});
    let why = |f: &mut Facts| f.stretches = Err("no inputs".into());
    case(why, p.clone(), SHARE, "not_judged", "not_judged");
    case(
        |f| f.stretches = Ok(vec![]),
        p,
        SHARE,
        "not_judged",
        "not_judged",
    );
}

#[test]
fn a_limit_gauge_over_its_limit_fails_unless_that_much_was_allowed() {
    let over = |f: &mut Facts| f.limits[0].over_db = Ok(0.4);
    case(over, json!({}), LIMIT, "fail", "fail");
    case(over, json!({"limit_over_db": 0.4}), LIMIT, "pass", "pass");
    case(over, json!({"limit_over_db": 0.3}), LIMIT, "fail", "fail");
}

#[test]
fn a_limit_gauge_that_cannot_be_read_is_not_judged_and_says_which() {
    let mut f = good();
    f.limits[0].over_db = Err("the run did not record its inputs".into());
    let v = says(&f, json!({}));
    assert_eq!(v["verdict"], "not_judged");
    let why = v["reasons"][0].as_str().unwrap();
    assert!(
        why.contains("Mast") && why.contains("did not record"),
        "{why}"
    );
}

#[test]
fn an_alarm_is_counted_and_fails_only_where_none_was_allowed() {
    let one = |f: &mut Facts| {
        f.alarms = Ok(Alarms {
            at_level: 1,
            before: 0,
            ..Alarms::default()
        })
    };
    case(
        one,
        json!({"alarms": "recorded"}),
        ALARM,
        "not asked",
        "pass",
    );
    case(one, json!({"alarms": "none"}), ALARM, "fail", "fail");
    let mut f = good();
    one(&mut f);
    assert_eq!(says(&f, json!({}))["alarms"]["at_level"], 1);
}

#[test]
fn an_alarm_on_the_way_up_is_not_one_at_full_level() {
    let before = |f: &mut Facts| {
        f.alarms = Ok(Alarms {
            before: 3,
            ..Alarms::default()
        })
    };
    case(before, json!({"alarms": "none"}), ALARM, "pass", "pass");
    // The log of a Random run from before an alarm's end was written.
    let old = |f: &mut Facts| {
        before(f);
        f.alarms.as_mut().unwrap().unknown = true;
    };
    case(
        old,
        json!({"alarms": "none"}),
        ALARM,
        "not_judged",
        "not_judged",
    );
}

#[test]
fn a_log_that_cannot_be_read_leaves_no_alarm_not_judged() {
    let none = |f: &mut Facts| f.alarms = Err("log.jsonl: gone".into());
    case(
        none,
        json!({"alarms": "none"}),
        ALARM,
        "not_judged",
        "not_judged",
    );
}

#[test]
fn one_failure_fails_a_run_with_conditions_that_were_not_judged() {
    let both = |f: &mut Facts| {
        f.reason = "abort".into();
        f.limits[0].over_db = Err("no".into());
    };
    case(both, json!({}), DONE, "fail", "fail");
}

#[test]
fn every_other_module_is_not_judged_by_name() {
    for module in [
        "sine",
        "shock",
        "srs",
        "twr",
        "mixed",
        "mimo_sine",
        "mimo_shock",
        "mimo_mixed",
        "mimo_twr",
        "modal_test",
        "playback",
        "recorder",
        "explorer",
    ] {
        let mut f = good();
        f.module = module.into();
        let v = says(&f, all());
        assert_eq!(v["verdict"], "not_judged", "{module}");
        assert_eq!(v["checks"], json!([]));
        let why = v["reasons"][0].as_str().unwrap();
        assert!(
            why.contains(&format!("exists yet for {module} runs")),
            "{why}"
        );
        assert!(why.contains("a person"), "{why}");
    }
}

#[test]
fn a_parameter_that_cannot_be_meant_is_refused() {
    for (p, word) in [
        (json!({"lines": 95}), "no parameter"),
        (json!({"lines_percent": 0}), "lines_percent"),
        (json!({"lines_percent": 100.5}), "lines_percent"),
        (json!({"lines_percent": "95"}), "lines_percent"),
        (json!({"time_percent": -1}), "time_percent"),
        (json!({"full_level_s": 0}), "full_level_s"),
        (json!({"limit_over_db": -0.1}), "limit_over_db"),
        (json!({"limit_over_db": 6.1}), "limit_over_db"),
        (json!({"alarms": "some"}), "alarms"),
        (json!({"alarms": 0}), "alarms"),
    ] {
        let why = Terms::read(&asks(p.clone())).unwrap_err();
        assert!(why.contains(word), "{p}: {why}");
    }
}

fn step(p: Value) -> ConfirmStep {
    ConfirmStep {
        name: RECIPE.into(),
        criteria: Value::Null,
        version: Some(1),
        digest: None,
        run: None,
        inputs: Vec::new(),
        parameters: asks(p),
        loosen: Vec::new(),
    }
}

/// The verdict is one the runner's own judge of verdicts takes, with words a person reads.
#[test]
fn the_verdict_is_read_as_any_recipes_verdict() {
    let ok = judge_recipe_verdict(&step(all()), &says(&good(), all())).unwrap();
    assert!(ok.contains("7 passed, 0 failed"), "{ok}");
    let mut f = good();
    f.reason = "abort".into();
    f.controls[1] = share("2Z", 100);
    let no = judge_recipe_verdict(&step(json!({})), &says(&f, json!({}))).unwrap_err();
    assert!(no.contains("run completed (end is"), "{no}");
    assert!(no.contains("control inside tolerance on 2Z"), "{no}");
    assert!(!no.contains("null"), "{no}");
    let open = not_judged("the run's record has no end", &Map::new());
    let no = judge_recipe_verdict(&step(json!({})), &open).unwrap_err();
    assert!(
        no.contains("could not be judged") && no.contains("no end"),
        "{no}"
    );
}

#[test]
fn a_verdict_changed_later_no_longer_matches_its_seal() {
    let mut v = says(&good(), all());
    assert_eq!(v["seal"], json!(seal(&v)));
    v["verdict"] = json!("fail");
    assert_ne!(v["seal"], json!(seal(&v)));
}

/// The rules of the judgment read nothing: what they need is in the facts.
#[test]
fn the_judgment_reaches_nothing_outside_itself() {
    let path = Path::new(env!("CARGO_MANIFEST_DIR")).join("src/judgment/mod.rs");
    let text = std::fs::read_to_string(path).unwrap();
    for word in [
        "std::fs",
        "std::time",
        "std::path",
        "tokio",
        "crate::server",
    ] {
        assert!(!text.contains(word), "{word}");
    }
}

// ---- the records -----------------------------------------------------------------------------

fn golden(module: &str) -> PathBuf {
    Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../../schema/golden/runs")
        .join(module)
}

fn verdict_of(folder: &Path, p: Value) -> Value {
    let p = asks(p);
    let terms = Terms::read(&p).unwrap();
    judge(&read(folder, &terms).unwrap(), &terms, &p)
}

#[test]
fn the_example_mimo_random_run_passes_what_its_record_can_show() {
    let v = verdict_of(
        &golden("mimo_random"),
        json!({"time_percent": 50, "alarms": "none"}),
    );
    assert_eq!(v["run"]["run_uid"], "golden-mimo-random");
    assert_eq!(v["verdict"], "pass", "{v:#}");
    assert_eq!(v["counts"]["passed"], 8, "{v:#}");
}

#[test]
fn the_example_random_run_passes_with_its_limit_gauge() {
    let v = verdict_of(&golden("random"), json!({}));
    assert_eq!(v["verdict"], "pass", "{v:#}");
    assert_eq!(result(&v, LIMIT), "pass");
    // Its log has two alarms at full level, each with its end: counted, and a failure only where
    // none was allowed.
    assert_eq!(v["alarms"], json!({"at_level": 2, "before": 0}));
    let v = verdict_of(&golden("random"), json!({"alarms": "none"}));
    assert_eq!(v["verdict"], "fail", "{v:#}");
    assert_eq!(result(&v, ALARM), "fail");
    assert_eq!(result(&v, LIMIT), "pass");
    // Half a second at full level is no whole average of 120 degrees of freedom.
    let v = verdict_of(&golden("random"), json!({"time_percent": 90}));
    assert_eq!(result(&v, SHARE), "not_judged", "{v:#}");
}

#[test]
fn the_example_run_of_every_other_module_is_read_and_not_judged() {
    let mut read_ = 0;
    for f in std::fs::read_dir(golden("")).unwrap() {
        let folder = f.unwrap().path();
        let name = folder.file_name().unwrap().to_string_lossy().into_owned();
        if ["random", "mimo_random"].contains(&name.as_str()) || !folder.join("end.json").is_file()
        {
            continue;
        }
        let v = verdict_of(&folder, json!({}));
        assert_eq!(v["verdict"], "not_judged", "{name}");
        read_ += 1;
    }
    assert!(read_ >= 10, "{read_}");
}

/// A made-up run: `spec` changes what is written.
struct Made {
    dir: PathBuf,
}

impl Drop for Made {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

const FS: f64 = 1024.0;
const N: usize = 128;
/// The frames at full level.
const FROM: usize = 1000;
const TO: usize = FROM + 60 * 1024;

fn put(path: PathBuf, v: &Value) {
    std::fs::create_dir_all(path.parent().unwrap()).unwrap();
    std::fs::write(path, v.to_string()).unwrap();
}

fn doubles(v: &[f64]) -> Vec<u8> {
    v.iter().flat_map(|v| v.to_le_bytes()).collect()
}

/// White noise of spectral density 1 at [`FS`], the same every time.
fn noise(n: usize, seed: u64) -> Vec<f64> {
    let mut s = seed;
    let mut next = || {
        s ^= s << 13;
        s ^= s >> 7;
        s ^= s << 17;
        (s >> 11) as f64 / (1u64 << 53) as f64
    };
    let rms = (FS / 2.0f64).sqrt();
    (0..n)
        .map(|_| (0..12).map(|_| next()).sum::<f64>() - 6.0)
        .map(|v| v * rms)
        .collect()
}

impl Made {
    fn new(name: &str, module: &str, resolved: Value, inputs: &[Vec<f64>]) -> Made {
        let dir = std::env::temp_dir().join(format!("run-judgment-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        let m = Made { dir };
        put(m.at("run.json"), &json!({"test": module, "run_uid": name}));
        put(
            m.at("end.json"),
            &json!({"outcome": {
                "reason": "completed", "message": "", "full_level_s": 60.0, "judged_on": "it",
                "judged": [{"index": 1, "label": "1Z", "role": "control", "judged": 10,
                            "within": 10}],
                "spectra": {"record": 0, "why": "full_level"}}}),
        );
        let mut setup = json!({"resolved": resolved,
                               "derived": {"band": {"lines": [10, 50]}}});
        setup["resolved"]["schedule"] = json!({"full_level_s": 60.0});
        put(m.at("setup.json"), &setup);
        let state = |from: &str, to: &str, frame: usize| {
            json!({"kind": "state", "frame": frame, "data": {"from": from, "to": to}}).to_string()
        };
        let log = [
            state("idle", "engaged", 10),
            state("engaged", "full_level", FROM),
            state("full_level", "stopped", TO),
        ];
        std::fs::write(m.at("log.jsonl"), log.join("\n") + "\n").unwrap();
        m.stream(inputs, json!({}));
        m
    }

    fn at(&self, name: &str) -> PathBuf {
        self.dir.join(name)
    }

    fn stream(&self, inputs: &[Vec<f64>], change: Value) {
        let frames = inputs.first().map_or(0, Vec::len);
        let mut d = json!({"fs_hz": FS, "first_station_frame": 0, "frames": frames, "gaps": [],
                           "complete": true, "fault": null,
                           "channels": (1..=inputs.len()).map(|i| json!({"index": i}))
                               .collect::<Vec<_>>()});
        for (k, v) in change.as_object().unwrap() {
            d[k] = v.clone();
        }
        put(self.at("streams/inputs/stream.json"), &d);
        let bytes: Vec<u8> = (0..frames)
            .flat_map(|f| inputs.iter().map(move |c| c[f] as f32))
            .flat_map(f32::to_le_bytes)
            .collect();
        std::fs::write(self.at("streams/inputs/telemetry.f32"), bytes).unwrap();
    }

    /// A result of `f8` arrays, one record or more.
    fn result(&self, name: &str, arrays: &[(&str, Vec<usize>)], records: &[Vec<f64>]) {
        let mut offset = 0;
        let described: Vec<Value> = arrays
            .iter()
            .map(|(name, shape)| {
                let a = json!({"name": name, "dtype": "f8", "shape": shape, "offset": offset});
                offset += 8 * shape.iter().product::<usize>();
                a
            })
            .collect();
        put(
            self.at(&format!("results/{name}.json")),
            &json!({"arrays": described, "channels": {"responses": [2]}}),
        );
        let bin: Vec<u8> = records.iter().flat_map(|r| doubles(r)).collect();
        std::fs::write(self.at(&format!("results/{name}.bin")), bin).unwrap();
    }

    fn mimo(name: &str, ceiling: f64) -> Made {
        let quiet: Vec<f64> = noise(TO + 100, 7).iter().map(|v| v * 0.1).collect();
        let mut limit = noise(TO + 100, 9);
        // Loud before full level, which is not judged.
        limit[..FROM].iter_mut().for_each(|v| *v *= 100.0);
        Made::new(
            name,
            "mimo_random",
            json!({"estimation": {"n_pts": N, "window": "hann"},
                   "channels": {"limits": [{"channel": 2, "label": "Mast",
                                            "ceiling": ceiling}]}}),
            &[quiet, limit],
        )
    }

    fn random(name: &str, inputs: &[Vec<f64>], control: Value) -> Made {
        let m = Made::new(
            name,
            "random",
            json!({"acquisition": {"n_pts": N}, "limits": [],
                   "control_channels": (1..=inputs.len()).collect::<Vec<_>>(),
                   "control": control}),
            inputs,
        );
        let f: Vec<f64> = (10..50).map(|k| k as f64 * FS / N as f64).collect();
        let shape = vec![f.len()];
        let mut all = f.clone();
        all.extend(vec![0.5; f.len()]);
        all.extend(vec![2.0; f.len()]);
        let arrays = [
            ("frequency", shape.clone()),
            ("alarm_low", shape.clone()),
            ("alarm_high", shape),
        ];
        m.result("reference", &arrays, &[all]);
        m
    }
}

fn over(m: &Made) -> f64 {
    let f = read(&m.dir, &Terms::read(&Map::new()).unwrap()).unwrap();
    f.limits[0].over_db.clone().unwrap()
}

/// Noise of density 1 against a ceiling of 1, 2 and a half: the worst of 40 lines over 960
/// averages reads within half a decibel of it, and what was louder before full level is not in
/// it.
#[test]
fn a_mimo_limit_gauge_is_read_from_the_recorded_inputs() {
    for (name, ceiling, wanted) in [("one", 1.0, 0.0), ("two", 2.0, -3.01), ("half", 0.5, 3.01)] {
        let m = Made::mimo(name, ceiling);
        let got = over(&m);
        assert!((got - wanted).abs() < 0.6, "{ceiling}: {got}");
        let v = verdict_of(&m.dir, json!({"limit_over_db": 1}));
        let result = if ceiling < 1.0 { "fail" } else { "pass" };
        assert_eq!(v["verdict"], result, "{v:#}");
    }
}

#[test]
fn a_mimo_limit_gauge_without_whole_inputs_is_not_judged() {
    let m = Made::mimo("broken", 2.0);
    let why = || {
        let f = read(&m.dir, &Terms::read(&Map::new()).unwrap()).unwrap();
        f.limits[0].over_db.clone().unwrap_err()
    };
    // Each names the gauge and the input it lacked.
    let whole = |w: &str| {
        assert!(
            why().contains(&format!("of Mast (channel 2): {w}")),
            "{}",
            why()
        )
    };
    let x = [vec![0.0; TO + 100], vec![0.0; TO + 100]];
    m.stream(&x, json!({"gaps": [[100, 5]]}));
    whole("the recorded inputs have a gap");
    m.stream(&x, json!({"complete": false}));
    whole("the recorded inputs are not whole");
    m.stream(&x[..1], json!({}));
    whole("the recorded inputs do not have channel 2");
    m.stream(&[vec![0.0; TO - 1], vec![0.0; TO - 1]], json!({}));
    whole("the recorded inputs do not cover the time at full level");
    std::fs::remove_dir_all(m.at("streams")).unwrap();
    whole("the run did not record its inputs");
    let v = verdict_of(&m.dir, json!({}));
    assert_eq!(v["verdict"], "not_judged", "{v:#}");
    let reasons = v["reasons"].to_string();
    assert!(reasons.contains("Mast (channel 2)"), "{reasons}");
}

/// Random's log has an alarm's beginning and its end: one that ended before full level is not
/// one there, and one that stood when full level was reached is.
#[test]
fn a_random_alarm_is_judged_by_when_it_ended() {
    let m = Made::random("alarms", &[vec![0.0; 10]], json!({}));
    let state = |from: &str, to: &str, frame: usize| json!({"kind": "state", "frame": frame, "data": {"from": from, "to": to}});
    let alarm = |event: Value, frame: usize| json!({"kind": "alarm", "frame": frame, "data": {"event": event, "kind": "envelope"}});
    let (begins, ends) = (json!("alarm"), json!("alarm_cleared"));
    let none = json!({"alarms": "none"});
    let judged = |entries: &[Value]| {
        let mut log = vec![
            state("idle", "engaged", 10),
            state("engaged", "full_level", FROM),
            state("full_level", "stopped", TO),
        ];
        log.extend_from_slice(entries);
        // At one frame the state's entry is written first.
        log.sort_by_key(|e| e["frame"].as_u64());
        let text: Vec<String> = log.iter().map(Value::to_string).collect();
        std::fs::write(m.at("log.jsonl"), text.join("\n") + "\n").unwrap();
        let v = verdict_of(&m.dir, none.clone());
        let n = v["alarms"]["at_level"].as_u64().unwrap();
        (result(&v, ALARM).to_owned(), n)
    };
    let says = |r: &str, n: u64| (r.to_owned(), n);
    let before = alarm(begins.clone(), 100);
    assert_eq!(judged(&[]), says("pass", 0));
    assert_eq!(
        judged(&[before.clone(), alarm(ends.clone(), 200)]),
        says("pass", 0)
    );
    assert_eq!(
        judged(&[before.clone(), alarm(ends.clone(), FROM)]),
        says("pass", 0),
        "the loop that reached full level judged it clear"
    );
    assert_eq!(
        judged(&[before.clone(), alarm(ends.clone(), FROM + 1)]),
        says("fail", 1)
    );
    assert_eq!(
        judged(std::slice::from_ref(&before)),
        says("fail", 1),
        "it never ended"
    );
    assert_eq!(
        judged(&[
            before,
            alarm(ends.clone(), 200),
            alarm(begins, FROM + 5),
            alarm(ends, FROM + 6)
        ]),
        says("fail", 1)
    );
    // A log from before the end was written.
    assert_eq!(judged(&[alarm(Value::Null, 100)]), says("not_judged", 0));
    assert_eq!(judged(&[alarm(Value::Null, FROM + 5)]), says("fail", 1));
}

/// A log that lost its lines says nothing of the alarms that were in them.
#[test]
fn a_log_without_its_lines_leaves_no_alarm_not_judged() {
    let m = Made::random("cut-log", &[vec![0.0; 10]], json!({}));
    let judged = || {
        let v = verdict_of(&m.dir, json!({"alarms": "none"}));
        result(&v, ALARM).to_owned()
    };
    let log = std::fs::read_to_string(m.at("log.jsonl")).unwrap();
    assert_eq!(judged(), "pass");
    let lines: Vec<&str> = log.lines().collect();
    let alarm = json!({"kind": "alarm", "frame": FROM + 5,
                       "data": {"event": "alarm", "kind": "envelope"}})
    .to_string();
    for (what, text) in [
        ("empty", String::new()),
        ("cut before full level", format!("{}\n", lines[0])),
        ("cut at full level", format!("{}\n{}\n", lines[0], lines[1])),
        (
            "a line in the middle",
            format!("{}\n{}\n{{\n{alarm}\n{}\n", lines[0], lines[1], lines[2]),
        ),
        ("a line after the last state", format!("{log}{{\n{alarm}\n")),
    ] {
        std::fs::write(m.at("log.jsonl"), text).unwrap();
        assert_eq!(judged(), "not_judged", "{what}");
    }
    // The line being written when the computer stopped.
    std::fs::write(m.at("log.jsonl"), format!("{log}{{\"kind\": \"al")).unwrap();
    assert_eq!(judged(), "pass");
}

/// Four loops of two controls and two lines: the third has one line out, and the one before
/// full level is not counted.
#[test]
fn a_mimo_share_of_time_is_counted_loop_by_loop() {
    let m = Made::mimo("loops", 2.0);
    let two = vec![2, 2];
    let edges = [vec![0.5; 4], vec![2.0; 4]].concat();
    m.result(
        "reference",
        &[("alarm_lower", two.clone()), ("alarm_upper", two.clone())],
        &[edges],
    );
    let loops: [[f64; 4]; 4] = [
        [9.0; 4],
        [1.0; 4],
        [1.0, 1.0, 3.0, 1.0],
        [1.9, 0.6, 1.0, 1.0],
    ];
    let records: Vec<Vec<f64>> = loops.iter().map(|l| l.to_vec()).collect();
    m.result("control_spectra", &[("values", two)], &records);
    let index = |k: usize| json!({"loop_index": k + 5, "at_full_level": k > 0}).to_string();
    let lines = (0..4).map(index).collect::<Vec<_>>().join("\n");
    std::fs::write(m.at("results/control_spectra.jsonl"), &lines).unwrap();
    std::fs::write(m.at("results/drive_spectra.jsonl"), &lines).unwrap();
    let terms = Terms::read(&asks(json!({"time_percent": 50}))).unwrap();
    let f = read(&m.dir, &terms).unwrap();
    assert_eq!(f.stretches, Ok(vec![100.0, 50.0, 100.0]));
    let v = verdict_of(&m.dir, json!({"time_percent": 66.0}));
    assert_eq!(result(&v, SHARE), "pass", "{v:#}");
    let v = verdict_of(&m.dir, json!({"time_percent": 67.0}));
    assert_eq!(result(&v, SHARE), "fail", "{v:#}");
    // A loop whose spectra are missing is not counted as inside.
    let fewer = lines.rsplit_once('\n').unwrap().0;
    std::fs::write(m.at("results/control_spectra.jsonl"), fewer).unwrap();
    let v = verdict_of(&m.dir, json!({"time_percent": 50.0}));
    assert_eq!(result(&v, SHARE), "not_judged", "{v:#}");
}

/// What one control of two lost is not made up for by the other.
#[test]
fn a_control_without_its_readings_leaves_the_run_not_judged() {
    let m = Made::mimo("lost", 2.0);
    let two = vec![2, 2];
    let reference = |low: [f64; 4]| {
        m.result(
            "reference",
            &[("alarm_lower", two.clone()), ("alarm_upper", two.clone())],
            &[[low.to_vec(), low.map(|v| v * 4.0).to_vec()].concat()],
        );
    };
    let index = json!({"loop_index": 1, "at_full_level": true}).to_string() + "\n";
    reference([0.5; 4]);
    std::fs::write(m.at("results/control_spectra.jsonl"), &index).unwrap();
    std::fs::write(m.at("results/drive_spectra.jsonl"), &index).unwrap();
    let share = |values: [f64; 4]| {
        m.result(
            "control_spectra",
            &[("values", two.clone())],
            &[values.to_vec()],
        );
        let v = verdict_of(&m.dir, json!({"time_percent": 90}));
        result(&v, SHARE).to_owned()
    };
    assert_eq!(share([1.0; 4]), "pass");
    assert_eq!(share([1.0, 1.0, 1.0, f64::NAN]), "not_judged");
    assert_eq!(share([1.0, 1.0, f64::NAN, f64::NAN]), "not_judged");
    reference([0.5, 0.5, f64::NAN, f64::NAN]);
    assert_eq!(share([1.0; 4]), "not_judged");

    // A control of the setup that the outcome does not judge.
    let mut setup: Value =
        serde_json::from_slice(&std::fs::read(m.at("setup.json")).unwrap()).unwrap();
    setup["resolved"]["channels"]["controls"] =
        json!([{"channel": 1, "label": "1Z"}, {"channel": 3, "label": "3Z"}]);
    put(m.at("setup.json"), &setup);
    let v = verdict_of(&m.dir, json!({}));
    assert_eq!(v["verdict"], "not_judged", "{v:#}");
    let why = v["reasons"].to_string();
    assert!(why.contains("3Z") && !why.contains("1Z"), "{why}");
}

/// Random's time in stretches of one control average (100 frames of 128 samples, 12.5 s): a
/// response 6 dB up in the last quarter is out there and nowhere else.
#[test]
fn a_random_share_of_time_is_read_from_the_recorded_inputs() {
    let control = json!({"composite": "weighted_avg", "weights": [], "control_dof": 200});
    let mut x = noise(TO + 100, 5);
    let ask = asks(json!({"time_percent": 75}));
    let terms = Terms::read(&ask).unwrap();
    let whole = Made::random("steady", &[x.clone()], control.clone());
    let f = read(&whole.dir, &terms).unwrap();
    assert_eq!(
        f.stretches,
        Ok(vec![100.0; 5]),
        "the last ends with full level"
    );
    x[TO - 15 * 1024..].iter_mut().for_each(|v| *v *= 2.0);
    let late = Made::random("late", &[x], control);
    let s = read(&late.dir, &terms).unwrap().stretches.unwrap();
    assert_eq!(s[..3], [100.0; 3]);
    assert!(s[4] < 5.0, "{s:?}");
    assert_eq!(
        result(&verdict_of(&late.dir, json!({"time_percent": 90})), SHARE),
        "fail"
    );
}

/// Two controls 6 dB apart about the reference: which of them counts is the composite's.
#[test]
fn a_random_composite_is_made_as_the_controller_makes_it() {
    let at = |seed: u64, gain: f64| -> Vec<f64> {
        noise(TO + 100, seed).iter().map(|v| v * gain).collect()
    };
    let x = [at(5, 1.0), at(6, 2.0)];
    let terms = Terms::read(&asks(json!({"time_percent": 75}))).unwrap();
    for (composite, weights, inside) in [
        ("min", json!([]), true),
        ("max", json!([]), false),
        ("weighted_avg", json!([]), false),
        ("weighted_avg", json!([9, 1]), true),
    ] {
        let control = json!({"composite": composite, "weights": weights, "control_dof": 200});
        let m = Made::random(composite, &x, control);
        let s = read(&m.dir, &terms).unwrap().stretches.unwrap();
        assert_eq!(
            s.iter().all(|p| *p == 100.0),
            inside,
            "{composite} {weights}: {s:?}"
        );
    }
}

#[test]
fn a_run_that_is_not_finished_or_not_there_is_not_read() {
    let m = Made::mimo("open", 2.0);
    std::fs::remove_file(m.at("end.json")).unwrap();
    let terms = Terms::read(&Map::new()).unwrap();
    assert!(read(&m.dir, &terms).unwrap_err().contains("not finished"));
    assert!(read(&m.at("nowhere"), &terms).is_err());
}
