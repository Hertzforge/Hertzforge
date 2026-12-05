//! A Random run prints nothing to stderr on its healthy path unless the station
//! diagnostics are asked for (`HERTZFORGE_NI_DIAG`). The identification printed
//! its synthesis time for every segment and the playback a "cold prologue" line
//! at every cold start: hundreds of lines in a bench session's service log.
//!
//! The test runs itself again as a child process, so it reads the real stderr
//! of a short identification, once without the switch and once with it.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig};
use hertzforge_random::service::report::RunState;
use hertzforge_random::service::RandomService;
use hertzforge_random::LoopConfig;
use std::process::Command;

const CHILD: &str = "HERTZFORGE_QUIET_STDERR_CHILD";
const NAME: &str = "the_identification_is_quiet_on_stderr_unless_diagnostics_are_asked_for";

/// A short referenced identification on the demo Sim plant.
fn identify() {
    let lc = LoopConfig::demo_default();
    let backend = Box::new(
        hertzforge_hal_sim::SimConfig::new()
            .sample_rate_hz(lc.fs_hz)
            .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
            .noise_level(2e-4)
            .feedthrough(0.35)
            .shared_clock(true)
            .seed(0x5A5A_1234)
            .max_input_channels(1)
            .max_output_channels(1)
            .build(),
    );
    let mut t = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    ctrl.range_max = 100.0;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(ctrl);
    t.channels.push(drv);
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, 1.0e-4));
    bt.push(BreakpointRow::psd(2000.0, 1.0e-4));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule::manual_default();
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.pretest_max_vrms = Some(5.0);
    cfg.pretest_reference_db = Some(-20.0);
    cfg.pretest_start_vrms = Some(0.01);
    let mut s = RandomService::new(
        cfg,
        t,
        lc,
        backend,
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-quiet-stderr")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(2).expect("sysid");
    assert_eq!(s.state(), RunState::CoherenceGate);
}

fn child_stderr(diag: bool) -> String {
    let mut cmd = Command::new(std::env::current_exe().unwrap());
    cmd.args(["--exact", NAME, "--nocapture", "--test-threads=1"])
        .env(CHILD, "1")
        .env_remove("HERTZFORGE_NI_DIAG");
    if diag {
        cmd.env("HERTZFORGE_NI_DIAG", "1");
    }
    let out = cmd.output().expect("the child runs");
    assert!(
        out.status.success(),
        "the child failed: {}",
        String::from_utf8_lossy(&out.stderr)
    );
    String::from_utf8_lossy(&out.stderr).into_owned()
}

#[test]
fn the_identification_is_quiet_on_stderr_unless_diagnostics_are_asked_for() {
    if std::env::var_os(CHILD).is_some() {
        identify();
        return;
    }
    let quiet = child_stderr(false);
    assert!(
        !quiet.contains("pretest segment") && !quiet.contains("cold prologue"),
        "stderr without the switch: {quiet}"
    );
    let diag = child_stderr(true);
    assert!(
        diag.contains("pretest segment") && diag.contains("cold prologue"),
        "the diagnostics are still there with the switch: {diag}"
    );
}
