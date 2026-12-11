//! The simulated chamber in a bank: a condition holds once the temperature has
//! settled into its band for the hold time, and times out while the chamber is
//! stalled; a limit is reported once when crossed; every sample reaches the hook; a
//! limit that cannot be read is reported too, failing closed.

use sds_instruments::list;
use sds_instruments::{
    ArgType, Bank, CommandSpec, Condition, Error, Hold, Hooks, Instrument, LimitTrip, ReadingSpec,
};
use serde_json::{json, Map, Value};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

fn bank(extra: Value, hooks: Hooks) -> Bank {
    let mut e = json!({"name": "chamber", "driver": "simulated_chamber", "period_s": 0.05,
                       "start_c": 20, "tau_s": 0.2, "timeout_s": 0.5});
    for (k, v) in extra.as_object().unwrap() {
        e[k] = v.clone();
    }
    let entries = list::parse(&json!({"format": list::FORMAT, "instruments": [e]})).unwrap();
    Bank::start(list::build_all(entries), hooks)
}

fn at_25(hold_s: f64) -> Condition {
    Condition::parse(
        &json!({"reading": "temperature_c", "target": 25, "band": 0.2,
                             "hold_s": hold_s}),
    )
    .unwrap()
}

#[test]
fn the_condition_holds_once_settled_for_the_hold_time() {
    let b = bank(json!({}), Hooks::default());
    b.action("chamber", "set_temperature", &json!({"c": 25}))
        .unwrap();
    let t = Instant::now();
    b.wait(
        "chamber",
        &at_25(0.5),
        Duration::from_secs(10),
        Duration::from_millis(20),
    )
    .unwrap();
    let took = t.elapsed();
    // Within 0.2 of 25 from 20 takes ln(5/0.2) = 3.2 time constants, 0.64 s; then 0.5 s held.
    assert!(
        took >= Duration::from_millis(1000),
        "held too soon: {took:?}"
    );
    assert!(took < Duration::from_secs(4), "{took:?}");
}

#[test]
fn the_condition_times_out_while_stalled() {
    let b = bank(json!({}), Hooks::default());
    b.action("chamber", "stall", &json!({})).unwrap();
    b.action("chamber", "set_temperature", &json!({"c": 25}))
        .unwrap();
    let e = b
        .wait(
            "chamber",
            &at_25(0.2),
            Duration::from_millis(1500),
            Duration::from_millis(20),
        )
        .unwrap_err();
    assert!(matches!(e, Error::Timeout(_)), "{e:?}");
    let s = b.latest("chamber").unwrap().unwrap();
    assert_eq!(s.value("temperature_c"), Some(20.0), "{s:?}");
}

#[test]
fn a_failed_chamber_fails_the_condition_and_its_stream_says_so() {
    let b = bank(json!({}), Hooks::default());
    b.action("chamber", "fail", &json!({})).unwrap();
    std::thread::sleep(Duration::from_millis(200));
    assert!(matches!(
        b.holds("chamber", &at_25(0.0)),
        Err(Error::Failed(_))
    ));
    assert!(b.latest("chamber").unwrap().unwrap().fault.is_some());
}

#[test]
fn a_limit_is_reported_once_when_crossed_and_every_sample_reaches_the_hook() {
    let trips: Arc<Mutex<Vec<LimitTrip>>> = Arc::default();
    let samples = Arc::new(Mutex::new(0usize));
    let (t, s) = (trips.clone(), samples.clone());
    let hooks = Hooks {
        on_sample: Some(Arc::new(move |info, _| {
            assert_eq!(info.name, "chamber");
            *s.lock().unwrap() += 1;
        })),
        on_limit: Some(Arc::new(move |trip| t.lock().unwrap().push(trip))),
    };
    let b = bank(
        json!({"limits": [{"reading": "temperature_c", "above": 30}]}),
        hooks,
    );
    std::thread::sleep(Duration::from_millis(200));
    assert!(trips.lock().unwrap().is_empty());
    b.action("chamber", "set_temperature", &json!({"c": 40}))
        .unwrap();
    std::thread::sleep(Duration::from_millis(1000));
    let got = trips.lock().unwrap().clone();
    assert_eq!(got.len(), 1, "{got:?}");
    assert!(
        got[0].value.unwrap() > 30.0 && got[0].instrument == "chamber" && got[0].stop,
        "{got:?}"
    );
    let n = *samples.lock().unwrap();
    // one every 0.05 s asked; this Mac's timers have been measured at 0.15 s
    assert!(n >= 4, "{n} samples");
}

fn trips_into(trips: &Arc<Mutex<Vec<LimitTrip>>>) -> Hooks {
    let t = trips.clone();
    Hooks {
        on_sample: None,
        on_limit: Some(Arc::new(move |trip| t.lock().unwrap().push(trip))),
    }
}

/// Wait until `n` trips have come, at most 5 s.
fn until_trips(trips: &Arc<Mutex<Vec<LimitTrip>>>, n: usize) -> Vec<LimitTrip> {
    let until = Instant::now() + Duration::from_secs(5);
    loop {
        let got = trips.lock().unwrap().clone();
        if got.len() >= n || Instant::now() >= until {
            return got;
        }
        std::thread::sleep(Duration::from_millis(20));
    }
}

/// A limited chamber that fails: after three faulted samples in a row its limit is
/// unreadable, reported once, asking for a stop by default; once it reads again it
/// is armed again.
#[test]
fn a_limit_that_cannot_be_read_is_reported_once_and_stops_by_default() {
    let trips: Arc<Mutex<Vec<LimitTrip>>> = Arc::default();
    let b = bank(
        json!({"limits": [{"reading": "temperature_c", "above": 30}]}),
        trips_into(&trips),
    );
    std::thread::sleep(Duration::from_millis(300));
    assert!(
        trips.lock().unwrap().is_empty(),
        "a good chamber trips nothing"
    );
    b.action("chamber", "fail", &json!({})).unwrap();
    let got = until_trips(&trips, 1);
    assert_eq!(got.len(), 1, "{got:?}");
    let t = &got[0];
    assert!(t.stop && t.value.is_none(), "{t:?}");
    let why = t.unreadable.as_deref().unwrap();
    assert!(why.starts_with("3 of the last 5 samples failed"), "{why}");
    assert!(
        matches!(&b.holds_runs()[..], [sds_instruments::Hold::Tripped(t)] if t.unreadable.is_some()),
        "an unreadable limit holds runs: {:?}",
        b.holds_runs()
    );
    std::thread::sleep(Duration::from_millis(500));
    assert_eq!(trips.lock().unwrap().len(), 1, "reported once");
    b.action("chamber", "recover", &json!({})).unwrap();
    // Armed again once a whole window of samples reads it (5; this Mac's timers
    // have been measured at about 6 a second).
    let until = Instant::now() + Duration::from_secs(5);
    while !b.holds_runs().is_empty() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(b.holds_runs().is_empty(), "{:?}", b.holds_runs());
    b.action("chamber", "fail", &json!({})).unwrap();
    let got = until_trips(&trips, 2);
    assert_eq!(got.len(), 2, "armed again after a good reading: {got:?}");
}

/// `on_fault: "warn"` reports an unreadable limit without asking for a stop.
#[test]
fn on_fault_warn_reports_without_a_stop() {
    let trips: Arc<Mutex<Vec<LimitTrip>>> = Arc::default();
    let b = bank(
        json!({"limits": [{"reading": "temperature_c", "above": 30}], "on_fault": "warn"}),
        trips_into(&trips),
    );
    b.action("chamber", "fail", &json!({})).unwrap();
    let got = until_trips(&trips, 1);
    assert_eq!(got.len(), 1, "{got:?}");
    assert!(!got[0].stop && got[0].unreadable.is_some(), "{got:?}");
    assert!(list::parse(&json!({"format": list::FORMAT, "instruments": [
        {"name": "c", "driver": "simulated_chamber", "on_fault": "ignore"}]}))
    .is_err());
}

/// A driver stuck in a read for far longer than its timeout.
struct Stuck;

impl Instrument for Stuck {
    fn driver(&self) -> &'static str {
        "stuck"
    }
    fn commands(&self) -> Vec<CommandSpec> {
        Vec::new()
    }
    fn readings(&self) -> Vec<ReadingSpec> {
        vec![ReadingSpec::new("temperature_c", "degC")]
    }
    fn action(&mut self, _: &str, _: &Map<String, Value>) -> Result<Value, Error> {
        Ok(Value::Null)
    }
    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        std::thread::sleep(Duration::from_secs(30));
        Ok(vec![("temperature_c".into(), 20.0)])
    }
}

/// An instrument that gives no sample at all: the watch calls its limit unreadable
/// once it has been silent for its `silent_s` (3 x 0.05 + 2 x 0.5 s here).
#[test]
fn a_silent_instrument_with_a_limit_is_called_unreadable() {
    let trips: Arc<Mutex<Vec<LimitTrip>>> = Arc::default();
    let entries = list::parse(&json!({"format": list::FORMAT, "instruments": [
        {"name": "chamber", "driver": "simulated_chamber", "period_s": 0.05, "timeout_s": 0.5,
         "limits": [{"reading": "temperature_c", "above": 30}]}]}))
    .unwrap();
    let built = entries
        .into_iter()
        .map(|e| (e, Ok(Box::new(Stuck) as Box<dyn Instrument>)))
        .collect();
    let t = Instant::now();
    let _b = Bank::start(built, trips_into(&trips));
    let got = until_trips(&trips, 1);
    assert_eq!(got.len(), 1, "{got:?}");
    assert!(
        t.elapsed() >= Duration::from_millis(1150),
        "{:?}",
        t.elapsed()
    );
    assert!(got[0].stop, "{got:?}");
    let why = got[0].unreadable.as_deref().unwrap();
    assert!(why.starts_with("no sample for"), "{why}");
}

/// A limited reading that stays beyond its limit holds runs for as long as it is
/// beyond, not only at the edge.
#[test]
fn a_tripped_limit_holds_runs_while_it_stands() {
    let b = bank(
        json!({"start_c": 40, "limits": [{"reading": "temperature_c", "above": 30}]}),
        Hooks::default(),
    );
    let until = Instant::now() + Duration::from_secs(2);
    let mut seen_beyond = false;
    while Instant::now() < until {
        if let [Hold::Tripped(t)] = &b.holds_runs()[..] {
            assert_eq!(t.value, Some(40.0), "{t:?}");
            seen_beyond = true;
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    assert!(seen_beyond, "{:?}", b.holds_runs());
    std::thread::sleep(Duration::from_millis(500));
    assert_eq!(b.holds_runs().len(), 1, "still beyond, still held");
    b.action("chamber", "set_temperature", &json!({"c": 20}))
        .unwrap();
    let until = Instant::now() + Duration::from_secs(5);
    while !b.holds_runs().is_empty() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(b.holds_runs().is_empty(), "{:?}", b.holds_runs());
}

/// An instrument that answers by a script: each read a fault or a value, in turn.
struct Scripted {
    faults: Vec<bool>,
    k: usize,
    actions: Arc<Mutex<Vec<String>>>,
    read_ms: u64,
}

impl Instrument for Scripted {
    fn driver(&self) -> &'static str {
        "scripted"
    }
    fn commands(&self) -> Vec<CommandSpec> {
        vec![CommandSpec::new("set", &[("c", ArgType::Number)])]
    }
    fn readings(&self) -> Vec<ReadingSpec> {
        vec![ReadingSpec::new("temperature_c", "degC")]
    }
    fn action(&mut self, command: &str, _: &Map<String, Value>) -> Result<Value, Error> {
        self.actions.lock().unwrap().push(command.to_owned());
        Ok(Value::Null)
    }
    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        std::thread::sleep(Duration::from_millis(self.read_ms));
        let f = self.faults[self.k % self.faults.len()];
        self.k += 1;
        if f {
            Err(Error::Failed("no answer".into()))
        } else {
            Ok(vec![("temperature_c".into(), 20.0)])
        }
    }
}

fn scripted_bank(s: Scripted, timeout_s: f64, hooks: Hooks) -> Bank {
    let entries = list::parse(&json!({"format": list::FORMAT, "instruments": [
        {"name": "chamber", "driver": "simulated_chamber", "period_s": 0.05,
         "timeout_s": timeout_s, "limits": [{"reading": "temperature_c", "above": 30}]}]}))
    .unwrap();
    let e = entries.into_iter().next().unwrap();
    Bank::start(vec![(e, Ok(Box::new(s) as Box<dyn Instrument>))], hooks)
}

/// A limited instrument that has not given its first sample holds runs: its limits
/// are not live yet.
#[test]
fn a_limited_instrument_not_yet_read_holds_runs() {
    let b = scripted_bank(
        Scripted {
            faults: vec![false],
            k: 0,
            actions: Arc::default(),
            read_ms: 400,
        },
        2.0,
        Hooks::default(),
    );
    assert!(
        matches!(&b.holds_runs()[..], [Hold::NotYetRead(n)] if n == "chamber"),
        "{:?}",
        b.holds_runs()
    );
    let until = Instant::now() + Duration::from_secs(5);
    while !b.holds_runs().is_empty() && Instant::now() < until {
        std::thread::sleep(Duration::from_millis(20));
    }
    assert!(b.holds_runs().is_empty(), "{:?}", b.holds_runs());
}

/// A reading that fails 2 samples in 3, never 3 in a row, is still unreadable.
#[test]
fn faults_are_counted_over_a_window_not_only_in_a_row() {
    let trips: Arc<Mutex<Vec<LimitTrip>>> = Arc::default();
    let _b = scripted_bank(
        Scripted {
            faults: vec![true, true, false],
            k: 0,
            actions: Arc::default(),
            read_ms: 0,
        },
        0.5,
        trips_into(&trips),
    );
    let got = until_trips(&trips, 1);
    assert_eq!(got.len(), 1, "{got:?}");
    let why = got[0].unreadable.as_deref().unwrap();
    assert!(why.contains("of the last"), "{why}");
    std::thread::sleep(Duration::from_millis(500));
    assert_eq!(
        trips.lock().unwrap().len(),
        1,
        "once, while it stays unreadable"
    );
}

/// An action whose caller has given up never runs: here it waits behind a read
/// far longer than its timeout, its caller is told it timed out, and the
/// instrument never sees it.
#[test]
fn an_action_is_never_run_after_its_caller_gave_up() {
    let actions: Arc<Mutex<Vec<String>>> = Arc::default();
    let b = scripted_bank(
        Scripted {
            faults: vec![false],
            k: 0,
            actions: actions.clone(),
            read_ms: 1500,
        },
        0.2,
        Hooks::default(),
    );
    std::thread::sleep(Duration::from_millis(100));
    let r = b.action("chamber", "set", &json!({"c": 1}));
    assert!(matches!(r, Err(Error::Timeout(_))), "{r:?}");
    std::thread::sleep(Duration::from_millis(2500));
    assert!(
        actions.lock().unwrap().is_empty(),
        "{:?}",
        actions.lock().unwrap()
    );
}

/// The station's bounds on a number argument: a value outside them is refused
/// before it reaches the instrument; a bound on what the instrument does not take
/// leaves it out, said why.
#[test]
fn bounds_refuse_a_value_outside_them() {
    let b = bank(
        json!({"bounds": {"set_temperature": {"c": {"min": -40, "max": 70}}}}),
        Hooks::default(),
    );
    let e = b
        .action("chamber", "set_temperature", &json!({"c": 200}))
        .unwrap_err();
    assert!(matches!(e, Error::BadCommand(_)), "{e:?}");
    assert!(e.to_string().contains("-40 to 70"), "{e}");
    assert!(b
        .action("chamber", "set_temperature", &json!({"c": -41}))
        .is_err());
    b.action("chamber", "set_temperature", &json!({"c": 70}))
        .unwrap();
    let listed = b.info("chamber").unwrap().to_json();
    assert_eq!(
        listed["commands"][0]["bounds"]["c"],
        json!({"min": -40.0, "max": 70.0}),
        "{listed}"
    );
    for wrong in [
        json!({"bounds": {"heat": {"c": {"max": 1}}}}),
        json!({"bounds": {"set_temperature": {"x": {"max": 1}}}}),
    ] {
        let b = bank(wrong, Hooks::default());
        assert!(!b.has("chamber"));
        assert_eq!(b.problems().len(), 1, "{:?}", b.problems());
    }
    let parse = |e: Value| list::parse(&json!({"format": list::FORMAT, "instruments": e}));
    assert!(parse(json!([{"name": "c", "driver": "simulated_chamber",
                          "bounds": {"set_temperature": {"c": {"min": 5, "max": 1}}}}]))
    .is_err());
    assert!(parse(json!([{"name": "c", "driver": "simulated_chamber",
                          "bounds": {"set_temperature": {"c": {"low": 5}}}}]))
    .is_err());
}

/// Names a Windows file system reserves, and names that differ only by case, are
/// refused.
#[test]
fn reserved_and_case_twin_names_are_refused() {
    let parse = |e: Value| list::parse(&json!({"format": list::FORMAT, "instruments": e}));
    for name in ["CON", "nul", "Com1", "LPT9", "aux"] {
        let e = parse(json!([{"name": name, "driver": "simulated_chamber"}])).unwrap_err();
        assert!(e.contains("reserved"), "{name}: {e}");
    }
    let e = parse(json!([{"name": "chamber", "driver": "simulated_chamber"},
                         {"name": "Chamber", "driver": "simulated_chamber"}]))
    .unwrap_err();
    assert!(e.contains("only by case"), "{e}");
    assert!(
        parse(json!([{"name": "console", "driver": "simulated_chamber"},
                         {"name": "com10", "driver": "simulated_chamber"}]))
        .is_ok()
    );
}
