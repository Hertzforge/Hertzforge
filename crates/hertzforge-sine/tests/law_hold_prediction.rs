//! While the core holds the drive (`Hold::Probe`), a move of the prediction is
//! one the core has already dealt with: after a jump in the profile's target it
//! scaled the drive by the ratio of the targets, which is most of the
//! prediction's own move across the jump. The built-in law must not apply that
//! move again when the hold ends.
//!
//! Found on the shaker bench (Agentic Test Lab E4, a 1.278 g to 0.691 g step
//! at 25.5 Hz): the prediction fell 5.55 dB across the break while the core
//! held the drive it had scaled by 5.35 dB; on the first free tick the law
//! stepped half the prediction's move (-2.77 dB, cut to the 1 dB change cap),
//! a one-sample amplitude step that put a +1.9 dB transient on the article.

use hertzforge_sine::law::servo_blend::{ServoBlendLaw, ServoBlendParams, V_PREDICTION_STEP};
use hertzforge_sine::law::{Hold, LawValues, SineControlLaw, TickInputs};

const AMP: [f64; 1] = [1.0];
const PHASE: [f64; 1] = [0.0];

fn inputs(tick_index: u64, drive: f64, prediction_db: f64, hold: Hold) -> TickInputs<'static> {
    TickInputs {
        tick_index,
        dt_s: 0.01,
        frequency_hz: 26.0,
        sweep_rate_hz_per_s: 0.0,
        level_db: 0.0,
        target: 1.0,
        // On target: the servo asks for no change.
        measured: 1.0,
        channel_amplitude: &AMP,
        channel_phase_deg: &PHASE,
        drive,
        prediction_db: Some(prediction_db),
        hold,
        notch_ceiling: None,
        settling: false,
    }
}

#[test]
fn a_prediction_move_made_during_a_hold_is_not_applied_when_it_ends() {
    let mut law = ServoBlendLaw::new(&ServoBlendParams::default()).unwrap();
    let mut values = LawValues::new(4);
    law.engage(&inputs(0, 0.038, -28.4, Hold::Free), &mut values)
        .unwrap();
    law.tick(&inputs(1, 0.038, -28.4, Hold::Free), &mut values)
        .unwrap();
    // The target jumps: the core scales the drive and holds it while the
    // prediction has moved to the new frequency's.
    let held = 0.0206;
    for k in 2..50 {
        let out = law
            .tick(&inputs(k, held, -33.95, Hold::Probe), &mut values)
            .unwrap();
        assert_eq!(out.drive, held, "tick {k}: the held drive is the law's");
    }
    // The hold ends, on target, the prediction unchanged since the hold.
    let out = law
        .tick(&inputs(50, held, -33.95, Hold::Free), &mut values)
        .unwrap();
    let step_db = 20.0 * (out.drive / held).log10();
    let prediction_step = values.get(V_PREDICTION_STEP).unwrap();
    assert!(
        step_db.abs() < 0.05,
        "the first free tick moved the drive {step_db:+.2} dB (prediction step {prediction_step:+.2} dB)"
    );
}
