//! The IEPE settle gate's tests, kept at the path `tools/safety_tests.txt` lists
//! them under.
//!
//! The gate itself moved to `hertzforge-hal` (`hertzforge_hal::iepe_settle`,
//! 2026-12-16) so every backend with IEPE inputs runs the same code; it is
//! re-exported here so `hertzforge_hal_ni::iepe_settle` still resolves. The tests
//! stayed with the NI backend, which is where the bench cases they encode came from.

pub use hertzforge_hal::iepe_settle::*;

#[cfg(test)]
mod tests {
    use super::*;

    const FS: f64 = 8_533.333_333_333_334;
    const BLOCK: usize = 128;

    fn ch(index: u32, column: usize) -> SettleChannel {
        SettleChannel {
            physical: format!("cDAQ2Mod1/ai{}", index - 1),
            table_index: Some(index),
            column,
            range_v: 5.0,
        }
    }

    /// The bias step through a first-order high-pass, clipped at the rail the
    /// way a delta-sigma converter reads it: `bias * exp(-t / tau)`, at most
    /// 5.1237 V (the 512.37 g the bench recorded at 10 mV/g).
    fn coupled_step(bias_v: f64, tau_s: f64, t_s: f64) -> f64 {
        (bias_v * (-t_s / tau_s).exp()).min(5.1237)
    }

    /// Feed `columns` signals, each a function of time, until the settle leaves
    /// Pending; return the end state and the seconds watched.
    fn run(s: &mut IepeSettle, columns: &[&dyn Fn(f64) -> f64]) -> (SettleState, f64) {
        let n = columns.len();
        let mut frame = 0u64;
        loop {
            let mut block = vec![0.0; BLOCK * n];
            for f in 0..BLOCK {
                let t = (frame + f as u64) as f64 / FS;
                for (c, sig) in columns.iter().enumerate() {
                    block[f * n + c] = sig(t);
                }
            }
            frame += BLOCK as u64;
            let st = s.feed(&block, BLOCK);
            if st != SettleState::Pending {
                return (st, s.elapsed_s());
            }
        }
    }

    /// A 10 V bias behind a 0.5 Hz coupling (tau = 1 / pi s) rails the first
    /// block, then decays. Half-second windows move by about 0.8 of the offset
    /// left, so the drift is under 50 uV once the offset in the EARLIER window is under
    /// about 62 uV: ln(10 / 6.2e-5) / pi = 3.8 s at its middle, so ready at the
    /// close of the window after it, about 5 s. The
    /// report carries the pulse at the rail and the offset it was left at.
    #[test]
    fn a_ten_volt_bias_rails_then_settles_once_its_offset_stops_moving() {
        let mut s = IepeSettle::new(vec![ch(1, 0)], 1, FS);
        let (st, t) = run(
            &mut s,
            &[&|t| coupled_step(10.0, std::f64::consts::FRAC_1_PI, t)],
        );
        assert_eq!(st, SettleState::Settled);
        assert!((4.5..5.6).contains(&t), "ready at {t} s");
        let r = s.report().join("\n");
        assert!(r.contains("channel 1 (cDAQ2Mod1/ai0)"), "{r}");
        assert!(r.contains("peaked at 5.12 V"), "{r}");
        assert!(r.contains("settled; ready 5."), "{r}");
        assert!(r.contains("uV per 0.50 s"), "{r}");
    }

    /// The bench failure of 2026-11-23, as a test. A 10 mV/g accelerometer on the
    /// 9234 whose offset decays with a 0.72 s time constant (4.30 s to fall
    /// under 25 mV, as the bench saw). After the settle, the run's abort
    /// integrators (a first-order high-pass at 2 Hz, then two integrations,
    /// seeded on the first sample: `integrate_disp_mil`, which mirrors
    /// `hertzforge_engine::limits`) see what is left of the tail. Its
    /// displacement must stay well under the 200 mil limit Explorer aborted on.
    ///
    /// RED-MUTATION: put the old level criterion back (any window mean under
    /// 0.5 % of range counts, `SETTLE_DRIFT_FRACTION = 5e-3` on the drift
    /// here) and the run's displacement goes past 200 mil, as it did on the
    /// bench.
    #[test]
    fn what_the_settle_leaves_moves_the_displacement_abort_by_less_than_a_quarter_of_its_limit() {
        let tail = |t: f64| coupled_step(10.0, 0.72, t);
        let mut s = IepeSettle::new(vec![ch(1, 0)], 1, FS);
        let (st, t0) = run(&mut s, &[&tail]);
        assert_eq!(st, SettleState::Settled);
        let g_per_v = 1000.0 / 10.0; // 10 mV/g
        let peak_mil = integrate_disp_mil(|t| tail(t0 + t) * g_per_v, FS, 2.0, 10.0);
        assert!(
            peak_mil < 50.0,
            "{peak_mil} mil after a settle ready at {t0} s"
        );
        assert!((7.5..10.0).contains(&t0), "ready at {t0} s");
    }

    /// The block that aborted the first Explorer run is never called quiet: all
    /// 128 samples at the rail.
    #[test]
    fn a_block_at_the_rail_is_not_quiet() {
        let mut s = IepeSettle::with_times(vec![ch(1, 0)], 1, FS, 0.0, 1.0);
        assert_eq!(s.feed(&[5.1237; BLOCK], BLOCK), SettleState::Pending);
        assert_eq!(s.feed(&[5.1237; BLOCK], BLOCK), SettleState::Pending);
    }

    /// A channel that never comes off the rail (a circuit that is not there to
    /// discharge, or a sensor that is not IEPE) times out, and the refusal names
    /// it with what it was reading. A flat rail does not drift, so it is the
    /// peak that refuses it.
    ///
    /// RED-MUTATION: drop the peak test from a quiet window and this reds: a
    /// channel pinned at its rail is called settled at the second window.
    #[test]
    fn a_channel_that_stays_railed_refuses_and_says_what_it_reads() {
        let mut s = IepeSettle::with_times(vec![ch(1, 0)], 1, FS, SETTLE_WINDOW_S, 2.0);
        let (st, t) = run(&mut s, &[&|_| 5.1237]);
        assert_eq!(st, SettleState::TimedOut);
        assert!((2.0..2.1).contains(&t), "{t}");
        let msg = s.refusal();
        assert!(msg.contains("within 2 s"), "{msg}");
        assert!(
            msg.contains("channel 1 (cDAQ2Mod1/ai0) still reads an offset of 5.124 V"),
            "{msg}"
        );
        assert!(msg.contains("a 5.124 V peak"), "{msg}");
        assert!(s.report()[0].contains("did not settle"));
    }

    /// A constant offset is not motion: the abort integrators are seeded on the
    /// first sample, so the 9234's own offset error costs nothing, and the
    /// channel is ready at the second window.
    ///
    /// RED-MUTATION: judge the offset's level instead of its drift (a window
    /// mean under 50 uV) and this channel never settles.
    #[test]
    fn a_constant_offset_is_settled_at_the_second_window() {
        let mut s = IepeSettle::new(vec![ch(1, 0)], 1, FS);
        let (st, t) = run(&mut s, &[&|_| 0.003]);
        assert_eq!(st, SettleState::Settled);
        assert!(t < 2.0 * SETTLE_WINDOW_S + 0.1, "{t}");
        assert!(s.report()[0].contains("offset 3.00 mV"), "{:?}", s.report());
    }

    /// Ambient vibration does not hold a settled channel back: a large tone and a
    /// small one at a frequency that does not divide the window both average out
    /// of a half-second mean.
    #[test]
    fn zero_mean_vibration_does_not_hold_a_channel_back() {
        use std::f64::consts::TAU;
        let mut s = IepeSettle::new(vec![ch(1, 0)], 1, FS);
        let (st, t) = run(
            &mut s,
            &[&|t| 1.6 * (TAU * 400.0 * t).sin() + 0.002 * (TAU * 37.0 * t).sin()],
        );
        assert_eq!(st, SettleState::Settled);
        assert!(t < 2.0 * SETTLE_WINDOW_S + 0.1, "{t}");
    }

    /// A knock in a window spoils that window (its mean moved) and the next (its
    /// mean moved back), and the set is ready only after a quiet window beyond
    /// both.
    #[test]
    fn a_knock_spoils_its_window_and_the_next() {
        let mut s = IepeSettle::new(vec![ch(1, 0)], 1, FS);
        let knock = |t: f64| if (0.7..0.715).contains(&t) { 4.0 } else { 0.0 };
        let (st, t) = run(&mut s, &[&knock]);
        assert_eq!(st, SettleState::Settled);
        assert!(t > 1.9, "ready at {t} s, the knock was at 0.7 s");
    }

    /// Two IEPE inputs, each in its own column, with a single-ended column
    /// between them that is not watched: ready only when the slower one is.
    #[test]
    fn the_set_is_ready_when_its_slowest_channel_is() {
        let fast = |t: f64| coupled_step(10.0, 0.1, t);
        let other = |t: f64| 3.0 * (t * 0.7).sin();
        let slow = |t: f64| coupled_step(10.0, 0.5, t);
        let mut s = IepeSettle::new(vec![ch(1, 0), ch(3, 2)], 3, FS);
        let (st, t) = run(&mut s, &[&fast, &other, &slow]);
        assert_eq!(st, SettleState::Settled);
        // slow: drift 0.64 of the offset per window, under 50 uV once the offset
        // in the earlier window is under 78 uV: 0.5 * ln(10 / 7.8e-5) = 5.9 s at
        // its middle, ready at the close of the next
        assert!((6.4..7.6).contains(&t), "{t}");
        let r = s.report();
        assert!(
            r[0].contains("channel 1") && r[1].contains("channel 3"),
            "{r:?}"
        );
    }

    #[test]
    fn a_task_without_iepe_inputs_has_nothing_to_watch() {
        let s = IepeSettle::new(Vec::new(), 2, FS);
        assert!(s.is_empty());
        assert_eq!(s.state(), SettleState::Settled);
    }

    /// The abort integrators' displacement path, as `hertzforge_engine::limits`
    /// builds it: a first-order high-pass (bilinear) on acceleration seeded on the
    /// first sample, trapezoidal integration to velocity, the same high-pass on
    /// velocity, trapezoidal integration to displacement. Mirrored here because a
    /// backend does not depend on the engine. Returns the largest |displacement|
    /// in mil over `secs` of `accel_g(t)`.
    fn integrate_disp_mil(accel_g: impl Fn(f64) -> f64, fs: f64, hp_hz: f64, secs: f64) -> f64 {
        let k = (std::f64::consts::PI * hp_hz / fs).tan();
        let a = 1.0 / (1.0 + k);
        let b = (1.0 - k) / (1.0 + k);
        let dt = 1.0 / fs;
        let g = 386.088_582_677_165; // in/s^2 per g
        let (mut x1, mut y1, mut vel, mut va) = (accel_g(0.0) * g, 0.0, 0.0, 0.0);
        let (mut x2, mut y2, mut disp, mut dv) = (0.0, 0.0, 0.0f64, 0.0);
        let mut peak = 0.0f64;
        for n in 1..(secs * fs) as usize {
            let acc = accel_g(n as f64 * dt) * g;
            let hp_acc = a * (acc - x1) + b * y1;
            x1 = acc;
            y1 = hp_acc;
            vel += 0.5 * (va + hp_acc) * dt;
            va = hp_acc;
            let hp_vel = a * (vel - x2) + b * y2;
            x2 = vel;
            y2 = hp_vel;
            disp += 0.5 * (dv + hp_vel) * dt;
            dv = hp_vel;
            peak = peak.max(disp.abs() * 1000.0);
        }
        peak
    }
}
