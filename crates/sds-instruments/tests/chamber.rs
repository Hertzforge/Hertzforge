//! The simulated chamber in a bank: a condition holds once the temperature has
//! settled into its band for the hold time, and times out while the chamber is
//! stalled; a limit is reported once when crossed; every sample reaches the hook; a
//! limit that cannot be read is reported too, failing closed.

use sds_instruments::list;
use sds_instruments::{
    Bank, CommandSpec, Condition, Error, Hooks, Instrument, LimitTrip, ReadingSpec,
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
    assert!(why.contains("3 samples in a row failed"), "{why}");
    std::thread::sleep(Duration::from_millis(500));
    assert_eq!(trips.lock().unwrap().len(), 1, "reported once");
    b.action("chamber", "recover", &json!({})).unwrap();
    std::thread::sleep(Duration::from_millis(300));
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
