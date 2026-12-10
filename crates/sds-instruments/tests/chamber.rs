//! The simulated chamber in a bank: a condition holds once the temperature has
//! settled into its band for the hold time, and times out while the chamber is
//! stalled; a limit is reported once when crossed; every sample reaches the hook.

use sds_instruments::list;
use sds_instruments::{Bank, Condition, Error, Hooks, LimitTrip};
use serde_json::{json, Value};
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
        got[0].value > 30.0 && got[0].instrument == "chamber",
        "{got:?}"
    );
    let n = *samples.lock().unwrap();
    // one every 0.05 s asked; this Mac's timers have been measured at 0.15 s
    assert!(n >= 4, "{n} samples");
}
