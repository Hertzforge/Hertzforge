//! The factory resolves a hardware station's calibration once the service has
//! named its data folder, and only then: the station's provenance carries the
//! stamp every run records, and a policy that refuses an out-of-calibration
//! station refuses it before a backend exists. One test, because the data
//! folder is the process's.

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use hertzforge_station::calibration::{set_context, CalibrationContext, POLICY_FILE};
use hertzforge_station::{ni_station_from_scan, NiSelection, StationBuildError};

fn scan() -> Vec<DiscoveredDevice> {
    let dev = |id: &str, product: &str, n_in: usize, n_out: usize| {
        let mut d = DiscoveredDevice::new(id, product);
        d.serial = format!("SN-{id}");
        d.parent = Some("cDAQ1".into());
        d.inputs = (0..n_in)
            .map(|i| DiscoveredChannel::new(format!("{id}/ai{i}"), format!("ai{i}")))
            .collect();
        d.outputs = (0..n_out)
            .map(|i| DiscoveredChannel::new(format!("{id}/ao{i}"), format!("ao{i}")))
            .collect();
        d
    };
    let mut chassis = DiscoveredDevice::new("cDAQ1", "cDAQ-9178");
    chassis.serial = "SN-cDAQ1".into();
    vec![
        chassis,
        dev("Mod1", "NI 9234", 4, 0),
        dev("Mod2", "NI 9263", 0, 4),
    ]
}

fn sel() -> NiSelection {
    NiSelection {
        inputs: vec!["Mod1/ai0".into()],
        outputs: vec!["Mod2/ao0".into()],
        derive_inputs: 1,
        derive_outputs: 1,
        iepe: false,
        restrict_devices: vec![],
    }
}

#[test]
fn the_factory_stamps_a_hardware_station_and_honors_a_refusing_policy() {
    // No data folder named: no stamp, as before.
    set_context(None);
    let st = ni_station_from_scan(scan(), &sel(), 1024).unwrap();
    assert!(st.provenance.calibration.is_none());

    // A data folder with no records: the station is built, and says it is not calibrated.
    let root = std::env::temp_dir().join(format!("hf-station-factory-{}", std::process::id()));
    let _ = std::fs::remove_dir_all(&root);
    std::fs::create_dir_all(&root).unwrap();
    set_context(Some(CalibrationContext {
        data_root: root.clone(),
    }));
    let st = ni_station_from_scan(scan(), &sel(), 1024).unwrap();
    let stamp = st
        .provenance
        .calibration
        .as_ref()
        .expect("a hardware station is stamped");
    assert_eq!(
        serde_json::to_value(stamp).unwrap()["state"],
        "not_calibrated"
    );

    // The same station under a policy that refuses.
    std::fs::write(root.join(POLICY_FILE), r#"{"enforce": "refuse"}"#).unwrap();
    match ni_station_from_scan(scan(), &sel(), 1024) {
        Err(StationBuildError::Calibration(why)) => {
            assert!(why.contains("Not calibrated"), "{why}")
        }
        other => panic!("not refused: {:?}", other.map(|s| s.provenance.log_line())),
    }

    set_context(None);
    std::fs::remove_dir_all(root).unwrap();
}
