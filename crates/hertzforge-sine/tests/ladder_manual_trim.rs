//! A manual level trim moves the ladder's rung with the level, so a return to
//! auto judges the level the run is at. Before, the rung stayed where it was:
//! trimmed 12 dB down from full level and handed back to auto, the ladder
//! finished its full-level rule at -12 dB and the run read full level and
//! "Test complete" while it ran 12 dB under the test.

use hertzforge_sine::{LadderConfig, LadderPlan, RungFor};

fn ladder(start_db: f64) -> LadderPlan {
    LadderPlan::new(LadderConfig {
        sysid_level_db: -20.0,
        start_db,
        table_db: vec![-12.0, -9.0, -6.0, -3.0, 0.0],
        per_rung: RungFor::Sweeps(1),
        full_for: RungFor::Sweeps(2),
    })
    .unwrap()
}

#[test]
fn a_trim_down_from_full_level_does_not_finish_the_test_below_full_level() {
    let mut l = ladder(0.0);
    assert_eq!(l.rung_index(), 4);
    l.set_manual(true);
    assert_eq!(l.step_db(-12.0), -12.0);
    l.note_sweep_completed();
    l.set_manual(false);
    assert_eq!(l.level_db(), -12.0, "handing back to auto moved the level");
    l.note_sweep_completed();
    assert!(
        !(l.done() && l.level_db() < 0.0),
        "the ladder finished at {} dB on rung {}",
        l.level_db(),
        l.rung_index()
    );
    // The trim put the run on the -12 dB rung; auto climbs from there.
    assert_eq!(l.level_db(), -9.0);
    // From there auto climbs the ladder again and finishes at full level.
    for _ in 0..20 {
        if l.done() {
            break;
        }
        l.note_sweep_completed();
    }
    assert!(l.done());
    assert_eq!(l.level_db(), 0.0);
}

#[test]
fn a_trim_up_to_full_level_is_not_dropped_back_on_the_return_to_auto() {
    let mut l = ladder(-12.0);
    l.set_manual(true);
    assert_eq!(l.step_db(12.0), 0.0);
    l.set_manual(false);
    l.note_sweep_completed();
    assert_eq!(
        l.level_db(),
        0.0,
        "auto dropped the level to rung {}'s next",
        l.rung_index()
    );
    l.note_sweep_completed();
    assert!(l.done(), "two sweeps at full level did not finish the test");
}

#[test]
fn a_trim_between_rungs_climbs_from_the_rung_below_it() {
    let mut l = ladder(-12.0);
    l.set_manual(true);
    assert_eq!(l.step_db(5.0), -7.0);
    assert_eq!(l.rung_index(), 1, "the rung at or below -7 dB is -9 dB");
    l.set_manual(false);
    assert_eq!(l.level_db(), -7.0, "handing back to auto moved the level");
    l.note_sweep_completed();
    assert_eq!(l.level_db(), -6.0);
}
