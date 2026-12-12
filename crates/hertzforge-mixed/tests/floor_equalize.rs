//! The floor plays alone until it has equalized: its estimate holds the control
//! degrees of freedom and its rms is within 1 dB of the target. The estimate
//! takes only frames played at a steady level, so the floor's ramp in and its
//! soft start do not count toward it. When the settle time is short, the time
//! the grid needs is counted from when the floor stands at the start level, and
//! a floor that equalizes is let in as equalized, not on the timeout with a note
//! that says it did not.

mod common;
use common::*;
use hertzforge_mixed::{MixedEventKind, MixedPhase};

fn did_not_equalize(s: &hertzforge_mixed::MixedService) -> Vec<String> {
    s.log()
        .events()
        .iter()
        .filter_map(|e| match &e.kind {
            MixedEventKind::Note { text } if text.contains("did not equalize") => {
                Some(text.clone())
            }
            _ => None,
        })
        .collect()
}

/// A floor alone on the simulator plant, a 6 dB soft start and a 1 s settle
/// time: the grid's time for 60 degrees of freedom is the longer, and the floor
/// equalizes in it.
#[test]
fn a_floor_that_equalizes_comes_in_as_equalized_after_its_soft_start() {
    for soft_db in [6.0, 0.0] {
        let mut c = config(vec![floor(0.01), tone("t1", fixed(250.0), 0.5)]);
        c.soft_start_db = soft_db;
        c.floor_settle_s = 1.0;
        let mut s = engaged(c, DELAY);
        let mut t = 0.0;
        while s.live_status().phase == MixedPhase::FloorOnly {
            assert!(run_for(&mut s, 0.25), "{:?}", s.end_reason());
            t += 0.25;
            assert!(t < 60.0, "the floor never left floor only");
        }
        let notes = did_not_equalize(&s);
        assert!(
            notes.is_empty(),
            "soft start {soft_db} dB: the floor came in on the timeout after {t} s: {notes:?}"
        );
    }
}
