//! The reference meters: a SCPI meter against a fake SCPI line link, the simulated
//! meter in a bank, manual entry, and the station list's meter entries with their
//! reference blocks.

use sds_instruments::meter::{
    self, Function, ManualMeter, ScpiMeter, ScpiMeterSettings, Setup, SimMeterSettings,
    SimulatedMeter,
};
use sds_instruments::scpi::Link;
use sds_instruments::{list, Bank, Error, Hooks, Instrument};
use serde_json::{json, Map, Value};
use std::io;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// A fake SCPI meter on an in-memory link: every line it hears, and `READ?`
/// answering a fixed number.
struct FakeLine {
    heard: Arc<Mutex<Vec<String>>>,
    answer: Vec<u8>,
}

impl Link for FakeLine {
    fn send(&mut self, bytes: &[u8], _deadline: Instant) -> io::Result<()> {
        let line = String::from_utf8(bytes.to_vec()).unwrap();
        let line = line.trim_end().to_owned();
        if line.ends_with('?') {
            self.answer = match line.as_str() {
                "*IDN?" => b"FAKE,METER,1,1.0\n".to_vec(),
                "READ?" => b"+4.00012000E+00\n".to_vec(),
                _ => b"0\n".to_vec(),
            };
        }
        self.heard.lock().unwrap().push(line);
        Ok(())
    }

    fn recv(&mut self, buf: &mut [u8], _deadline: Instant) -> io::Result<usize> {
        let n = buf.len().min(self.answer.len());
        buf[..n].copy_from_slice(&self.answer[..n]);
        self.answer.drain(..n);
        Ok(n)
    }
}

fn scpi_entry() -> Map<String, Value> {
    json!({
        "name": "meter", "driver": "scpi_meter", "timeout_s": 1,
        "transport": {"usb": "1234:5678"},
        "before": ["*CLS"],
        "functions": {
            "dc_voltage": {
                "setup": ["CONF:VOLT:DC", "VOLT:DC:RANG {range}", "VOLT:DC:NPLC {nplc}",
                          "VOLT:DC:AZER {autozero}", "VOLT:DC:AVER:COUN {count}"],
                "autorange": ["VOLT:DC:RANG:AUTO 1"],
                "read": "READ?"
            },
            "ac_voltage": {
                "setup": ["CONF:VOLT:AC", "VOLT:AC:RANG {range}", "VOLT:AC:DET:BAND {bandwidth_hz}"],
                "read": "READ?"
            }
        },
        "reference": {"calibrated_on": "2026-03-01", "due_on": "2027-03-01",
                      "certificate": "C-0001", "spec": "meter.json"}
    })
    .as_object()
    .unwrap()
    .clone()
}

fn scpi_meter() -> (ScpiMeter, Arc<Mutex<Vec<String>>>) {
    let heard = Arc::new(Mutex::new(Vec::new()));
    let s = ScpiMeterSettings::from_entry(&scpi_entry(), Duration::from_secs(1)).unwrap();
    let link = FakeLine {
        heard: heard.clone(),
        answer: Vec::new(),
    };
    (ScpiMeter::with_link(s, Box::new(link)), heard)
}

fn configure(m: &mut dyn Instrument, s: &Setup) -> Result<Value, Error> {
    let spec = m
        .commands()
        .into_iter()
        .find(|c| c.name == "configure")
        .unwrap();
    let args = spec.check(&Value::Object(s.to_args()))?;
    m.action("configure", &args)
}

#[test]
fn a_scpi_meter_sends_its_station_lines_with_the_settings_in_place() {
    let (mut m, heard) = scpi_meter();
    let mut s = Setup::new(Function::DcVoltage);
    s.range = Some(10.0);
    s.nplc = Some(10.0);
    s.count = 4;
    configure(&mut m, &s).unwrap();
    assert_eq!(
        *heard.lock().unwrap(),
        [
            "*CLS",
            "CONF:VOLT:DC",
            "VOLT:DC:RANG 10",
            "VOLT:DC:NPLC 10",
            "VOLT:DC:AZER 1",
            "VOLT:DC:AVER:COUN 4"
        ]
    );
    let v = meter::reading(&m.action("measure", &Map::new()).unwrap()).unwrap();
    assert_eq!(v, 4.00012);
    assert_eq!(
        m.action("identify", &Map::new()).unwrap(),
        json!("FAKE,METER,1,1.0")
    );
}

#[test]
fn settings_left_to_the_meter_leave_their_lines_out_and_autorange_in() {
    let (mut m, heard) = scpi_meter();
    configure(&mut m, &Setup::new(Function::DcVoltage)).unwrap();
    assert_eq!(
        *heard.lock().unwrap(),
        [
            "*CLS",
            "CONF:VOLT:DC",
            "VOLT:DC:AZER 1",
            "VOLT:DC:AVER:COUN 1",
            "VOLT:DC:RANG:AUTO 1"
        ]
    );
}

#[test]
fn a_meter_is_configured_before_it_measures_and_only_for_its_functions() {
    let (mut m, _) = scpi_meter();
    assert!(matches!(
        m.action("measure", &Map::new()),
        Err(Error::BadCommand(_))
    ));
    let e = configure(&mut m, &Setup::new(Function::Frequency)).unwrap_err();
    assert!(e.to_string().contains("no frequency function"), "{e}");
    assert!(m.readings().is_empty(), "a meter streams nothing");
    assert_eq!(
        m.action("reference", &Map::new()).unwrap()["due_on"],
        json!("2027-03-01")
    );
}

#[test]
fn the_station_list_checks_a_meters_lines_and_reference() {
    let ok = |e: Map<String, Value>| {
        list::parse(&json!({"format": list::FORMAT, "instruments": [Value::Object(e)]}))
    };
    assert!(ok(scpi_entry()).is_ok());
    let mut bad = scpi_entry();
    bad["functions"]["dc_voltage"]["setup"] = json!(["VOLT:DC:RANG {ragne}"]);
    assert!(ok(bad).unwrap_err().contains("holds a place"));
    let mut bad = scpi_entry();
    bad["functions"]["resistance"] = json!({"read": "READ?"});
    assert!(ok(bad).is_err());
    let mut bad = scpi_entry();
    bad["functions"]["dc_voltage"]["setup"] = json!(["CONF:VOLT:DC;*RST"]);
    assert!(ok(bad).is_err(), "no second command on a line");
    for reference in [
        json!({"calibrated_on": "2026-03-01", "due_on": "2026-03-01"}),
        json!({"calibrated_on": "2026-02-30", "due_on": "2027-03-01"}),
        json!({"calibrated_on": "2026-03-01"}),
        json!({"calibrated_on": "2026-03-01", "due_on": "2027-03-01", "by": "x"}),
    ] {
        let mut bad = scpi_entry();
        bad["reference"] = reference.clone();
        assert!(ok(bad).is_err(), "{reference}");
    }
    for e in [
        json!({"name": "m", "driver": "simulated_meter", "gain": 1.001, "noise": 1e-6}),
        json!({"name": "m", "driver": "manual_meter",
               "reference": {"calibrated_on": "2026-03-01", "due_on": "2027-03-01"}}),
    ] {
        assert!(ok(e.as_object().unwrap().clone()).is_ok(), "{e}");
    }
    for e in [
        json!({"name": "m", "driver": "simulated_meter", "gain": 0}),
        json!({"name": "m", "driver": "simulated_meter", "noise": -1}),
        json!({"name": "m", "driver": "manual_meter", "transport": {"usb": "1:2"}}),
    ] {
        assert!(ok(e.as_object().unwrap().clone()).is_err(), "{e}");
    }
}

/// The simulated meter in a bank, as the procedure will drive it: a set gain error
/// and offset on the value its probe gives, the noise falling with the count.
#[test]
fn a_simulated_meter_in_a_bank_reads_its_probe_with_its_set_error() {
    let entries = list::parse(&json!({"format": list::FORMAT, "instruments": [
        {"name": "meter", "driver": "simulated_meter", "gain": 1.0005, "offset": 0.0002,
         "period_s": 0.05, "timeout_s": 1}
    ]}))
    .unwrap();
    let truth = 4.0;
    let built: Vec<list::Built> = entries
        .into_iter()
        .map(|e| {
            let s = SimMeterSettings::from_entry(&e.members).unwrap();
            let m: Box<dyn Instrument> =
                Box::new(SimulatedMeter::with_probe(s, Box::new(move |_| truth)));
            (e, Ok(m))
        })
        .collect();
    let b = Bank::start(built, Hooks::default());
    let mut s = Setup::new(Function::DcVoltage);
    s.range = Some(10.0);
    b.action("meter", "configure", &Value::Object(s.to_args()))
        .unwrap();
    let v = meter::reading(&b.action("meter", "measure", &json!({})).unwrap()).unwrap();
    assert!((v - (4.0 * 1.0005 + 0.0002)).abs() < 1e-12, "{v}");
    // over range on the 1 V range
    s.range = Some(1.0);
    b.action("meter", "configure", &Value::Object(s.to_args()))
        .unwrap();
    assert!(b.action("meter", "measure", &json!({})).is_err());
}

#[test]
fn a_simulated_meters_noise_falls_with_its_count() {
    let spread = |count: u32| {
        let mut m = SimulatedMeter::new(SimMeterSettings {
            noise: 1e-3,
            value: 1.0,
            ..SimMeterSettings::default()
        });
        let mut s = Setup::new(Function::DcVoltage);
        s.count = count;
        configure(&mut m, &s).unwrap();
        let xs: Vec<f64> = (0..4000)
            .map(|_| meter::reading(&m.action("measure", &Map::new()).unwrap()).unwrap())
            .collect();
        let mean = xs.iter().sum::<f64>() / xs.len() as f64;
        (xs.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / (xs.len() - 1) as f64).sqrt()
    };
    let (one, sixteen) = (spread(1), spread(16));
    assert!((one / 1e-3 - 1.0).abs() < 0.05, "{one}");
    assert!((one / sixteen - 4.0).abs() < 0.3, "{one} {sixteen}");
}

/// Manual entry: nothing to measure until a value is entered, a non-number or an
/// over-range value refused, and each value taken once.
#[test]
fn manual_entry_answers_only_what_was_entered_and_only_once() {
    let mut m = ManualMeter::new(None);
    assert!(matches!(
        m.action("prompt", &Map::new()),
        Err(Error::BadCommand(_))
    ));
    let mut s = Setup::new(Function::DcVoltage);
    s.range = Some(10.0);
    configure(&mut m, &s).unwrap();
    let p = m.action("prompt", &Map::new()).unwrap();
    assert!(
        p.as_str().unwrap().contains("DC volts on the 10 V range"),
        "{p}"
    );
    let t = Instant::now();
    assert!(matches!(
        m.action("measure", &Map::new()),
        Err(Error::Timeout(_))
    ));
    assert!(t.elapsed() < Duration::from_millis(50), "no wait inside");
    let enter = m
        .commands()
        .into_iter()
        .find(|c| c.name == "enter")
        .unwrap();
    assert!(
        enter.check(&json!({"value": "4.0"})).is_err(),
        "a non-number"
    );
    let a = enter.check(&json!({"value": 40.0})).unwrap();
    assert!(m.action("enter", &a).is_err(), "beyond the range set");
    let a = enter.check(&json!({"value": 4.0001})).unwrap();
    m.action("enter", &a).unwrap();
    assert_eq!(m.action("measure", &Map::new()).unwrap(), json!(4.0001));
    assert!(m.action("measure", &Map::new()).is_err(), "taken once");
    // a new configure drops a value entered for the old one
    m.action("enter", &a).unwrap();
    configure(&mut m, &s).unwrap();
    assert!(m.action("measure", &Map::new()).is_err());
}
