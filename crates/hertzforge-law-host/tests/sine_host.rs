//! The law host's `sine-single` world: a Sine law file loads, is told apart
//! from the other worlds, reports its live parameters, and each way the
//! misbehaving Sine fixture goes wrong comes back as a named [`LawError`],
//! a late one stopped within its budget plus two epoch ticks (1 ms each).

use hertzforge_law_host::{
    AnyLaw, DeadlineClock, HostConfig, LawError, LawHost, Param, ParamValue, SineHold,
    SineIdentification, SineInputs, SineLawInstance, SineOutputRule, SineSetup,
};
use std::path::PathBuf;
use std::time::{Duration, Instant};

fn law_bytes(name: &str) -> Vec<u8> {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().expect("the test binary knows its own path");
    for dir in exe.ancestors().skip(1) {
        let p: PathBuf = dir.join("wasm32-wasip2").join("release").join(&file);
        if p.is_file() {
            return std::fs::read(&p).unwrap();
        }
    }
    panic!("the law file {file} is not built. Run `bash scripts/build_laws.sh`.");
}

const FIXTURE: &str = "law_fixture_sine_misbehave";
const SERVO: &str = "hertzforge_law_sine_servo";
const TEMPLATE: &str = "law_fixture_sine_template";
const BUDGET: Duration = Duration::from_secs(5);

/// The core's budget at the default 10 ms tick: a quarter of it.
const TICK_BUDGET: Duration = Duration::from_micros(2_500);

struct Ident {
    f: Vec<f64>,
    h: Vec<f64>,
    c: Vec<f64>,
    t: Vec<bool>,
    target: Vec<f64>,
}

fn ident() -> Ident {
    let f: Vec<f64> = (1..=400).map(|k| k as f64 * 2.0).collect();
    Ident {
        h: vec![0.5; f.len()],
        c: vec![0.99; f.len()],
        t: vec![true; f.len()],
        target: vec![1.0; f.len()],
        f,
    }
}

fn setup(i: &Ident) -> SineSetup<'_> {
    SineSetup {
        control_channels: 1,
        tick_s: 0.01,
        band_hz: (100.0, 500.0),
        drive_ceiling: 5.0,
        identification: SineIdentification {
            frequency_hz: &i.f,
            gain: &i.h,
            coherence: &i.c,
            trusted: &i.t,
            target: &i.target,
        },
    }
}

const AMP: [f64; 1] = [0.9];
const PHASE: [f64; 1] = [-10.0];

fn inputs(tick_index: u64, measured: f64, drive: f64) -> SineInputs<'static> {
    SineInputs {
        tick_index,
        dt_s: 0.01,
        frequency_hz: 200.0,
        sweep_rate_hz_per_s: 0.0,
        level_db: 0.0,
        target: 1.0,
        measured,
        channel_amplitude: &AMP,
        channel_phase_deg: &PHASE,
        drive,
        prediction_db: Some(20.0 * 2f64.log10()),
        hold: SineHold::Free,
        notch_ceiling: None,
        settling: false,
    }
}

fn instance(host: &LawHost, mode: &str, after: i64) -> SineLawInstance {
    let law = host.load_sine(&law_bytes(FIXTURE)).unwrap();
    let i = ident();
    law.instantiate(
        &setup(&i),
        &[
            Param::new("mode", ParamValue::Choice(mode.into())),
            Param::new("after", ParamValue::Integer(after)),
        ],
        BUDGET,
    )
    .unwrap()
}

/// Engage, then one tick against a response 1 dB low.
fn tick_once(
    mut law: SineLawInstance,
    budget: Duration,
) -> (SineLawInstance, Result<f64, LawError>, Duration) {
    let e = law
        .engage(&inputs(0, 0.0, 0.0), BUDGET)
        .expect("the engage is the built-in law's");
    assert!((e.drive - 2.0).abs() < 1e-12, "the prediction: {}", e.drive);
    let t0 = Instant::now();
    let r = law
        .tick(&inputs(1, 10f64.powf(-1.0 / 20.0), e.drive), budget)
        .map(|o| o.drive);
    (law, r, t0.elapsed())
}

#[test]
fn a_sine_law_file_loads_and_is_told_apart_from_the_other_worlds() {
    let host = LawHost::new(HostConfig::default()).unwrap();
    let bytes = law_bytes(SERVO);
    let any = host.load_any(&bytes).unwrap();
    assert!(matches!(any, AnyLaw::Sine(_)));
    assert_eq!(any.world(), "sine-single");
    assert_eq!(any.identity().name, "Servo blend");
    let law = host.load_sine(&bytes).unwrap();
    assert_eq!(law.live(), ["blend_w".to_string()]);
    let t = host.load_sine(&law_bytes(TEMPLATE)).unwrap();
    assert_eq!(t.live(), ["ki".to_string()]);
    assert!(matches!(host.load(&bytes), Err(LawError::NotALaw(_))));
    assert!(matches!(host.load_srs(&bytes), Err(LawError::NotALaw(_))));
    match host.load_sine(&law_bytes("hertzforge_law_shock_srs_ratio")) {
        Err(LawError::NotALaw(m)) => assert!(m.contains("shock law"), "{m}"),
        r => panic!("an SRS law loaded as a Sine one: {:?}", r.is_ok()),
    }
    match host.load_sine(&law_bytes("hertzforge_law_ratio")) {
        Err(LawError::NotALaw(m)) => assert!(m.contains("Random law"), "{m}"),
        r => panic!("a Random law loaded as a Sine one: {:?}", r.is_ok()),
    }
}

#[test]
fn the_servo_law_file_engages_on_the_prediction_and_moves_by_its_blend() {
    let host = LawHost::new(HostConfig::default()).unwrap();
    let law = host.load_sine(&law_bytes(SERVO)).unwrap();
    let i = ident();
    let mut inst = law.instantiate(&setup(&i), &[], BUDGET).unwrap();
    let e = inst.engage(&inputs(0, 0.0, 0.0), BUDGET).unwrap();
    assert!((e.drive - 2.0).abs() < 1e-12);
    let keys: Vec<&str> = e.values.iter().map(|v| v.key.as_str()).collect();
    assert_eq!(
        keys,
        [
            "servo_step_db",
            "prediction_step_db",
            "total_step_db",
            "servo_level_db"
        ]
    );
    let o = inst
        .tick(&inputs(1, 10f64.powf(-1.0 / 20.0), e.drive), BUDGET)
        .unwrap();
    assert!(o.drive > e.drive, "1 dB low: the drive rises");
    inst.adjust(&Param::new("blend_w", ParamValue::Number(0.2)), BUDGET)
        .unwrap();
    match inst.adjust(&Param::new("kp", ParamValue::Number(0.2)), BUDGET) {
        Err(LawError::ParamInvalid { key, .. }) => assert_eq!(key, "kp"),
        r => panic!("{r:?}"),
    }
    match inst.adjust(&Param::new("blend_w", ParamValue::Number(2.0)), BUDGET) {
        Err(LawError::ParamInvalid { key, .. }) => assert_eq!(key, "blend_w"),
        r => panic!("{r:?}"),
    }
}

#[test]
fn each_misbehaviour_is_a_named_error() {
    let host = LawHost::new(HostConfig::default()).unwrap();
    let rule = |r: &Result<f64, LawError>| match r {
        Err(LawError::BadSineOutput { rule, .. }) => Some(*rule),
        _ => None,
    };
    let (_, r, _) = tick_once(instance(&host, "ok", 1), BUDGET);
    assert!(r.unwrap() > 2.0);
    let (law, r, _) = tick_once(instance(&host, "trap", 1), BUDGET);
    assert!(
        matches!(&r, Err(LawError::Trap(m)) if m.contains("deliberate trap")),
        "{r:?}"
    );
    assert!(law.is_poisoned());
    let (law, r, _) = tick_once(instance(&host, "grow", 1), BUDGET);
    assert!(matches!(r, Err(LawError::Memory { .. })), "{r:?}");
    assert!(law.is_poisoned());
    let (_, r, took) = tick_once(instance(&host, "sleep", 1), BUDGET);
    assert!(
        r.is_ok() && took < Duration::from_secs(1),
        "a sleep returns at once: {took:?}"
    );
    let (_, r, _) = tick_once(instance(&host, "open_file", 1), BUDGET);
    assert!(
        matches!(&r, Err(LawError::Law(m)) if m.contains("every escape failed")),
        "{r:?}"
    );
    assert_eq!(
        rule(&tick_once(instance(&host, "nan", 1), BUDGET).1),
        Some(SineOutputRule::NonFinite)
    );
    assert_eq!(
        rule(&tick_once(instance(&host, "negative", 1), BUDGET).1),
        Some(SineOutputRule::Negative)
    );
    assert_eq!(
        rule(&tick_once(instance(&host, "undeclared", 1), BUDGET).1),
        Some(SineOutputRule::UndeclaredValue)
    );
    let (law, r, _) = tick_once(instance(&host, "law_error", 1), BUDGET);
    assert!(matches!(r, Err(LawError::Law(_))));
    assert!(!law.is_poisoned(), "the law's own error leaves it usable");
    let (law, r, _) = tick_once(instance(&host, "print", 1), BUDGET);
    assert!(r.is_ok());
    let out = law.guest_output();
    assert!(
        !out.stdout.is_empty() && out.stdout_dropped > 0,
        "{:?}",
        out.stdout_dropped
    );
    let mut law = instance(&host, "adjust_error", 1);
    match law.adjust(&Param::new("blend_w", ParamValue::Number(0.2)), BUDGET) {
        Err(LawError::Law(m)) => assert!(m.contains("deliberate refusal"), "{m}"),
        r => panic!("{r:?}"),
    }
    assert!(!law.is_poisoned(), "a refused change leaves the law usable");
}

/// At the core's own budget for a 10 ms tick, a spinning law and a law that
/// turns late are stopped within the budget plus about one epoch tick.
#[test]
fn a_late_sine_law_is_stopped_within_its_tick_budget_and_stays_stopped() {
    let host = LawHost::new(HostConfig::default()).unwrap();
    for mode in ["spin", "sleep_after"] {
        let mut law = instance(&host, mode, 1);
        let e = law.engage(&inputs(0, 0.0, 0.0), BUDGET).unwrap();
        if mode == "sleep_after" {
            law.tick(&inputs(1, 1.0, e.drive), TICK_BUDGET)
                .expect("the first tick answers");
        }
        let t0 = Instant::now();
        let r = law.tick(&inputs(2, 1.0, e.drive), TICK_BUDGET);
        let took = t0.elapsed();
        assert_eq!(
            r,
            Err(LawError::Deadline {
                budget: TICK_BUDGET
            }),
            "{mode}"
        );
        assert!(
            took >= TICK_BUDGET && took < TICK_BUDGET + Duration::from_millis(5),
            "{mode}: {took:?}"
        );
        assert!(matches!(
            law.tick(&inputs(3, 1.0, e.drive), TICK_BUDGET),
            Err(LawError::Poisoned(_))
        ));
    }
}

/// Timing list: at the 2.5 ms budget the core gives a call at a 10 ms tick, a
/// spinning law is stopped within two 1 ms epoch ticks of the budget (worst of
/// 20), so a late law ends by 4.5 ms, inside its tick. The deadline is real
/// time checked once an epoch tick, so one tick is the mechanism's own
/// overshoot; the second is the ticker thread's lateness and the trap's unwind.
/// A machine under other load can stretch this; a failure here is recorded,
/// not loosened.
#[test]
fn a_spinning_sine_law_is_stopped_within_two_epoch_ticks_of_its_budget() {
    let host = LawHost::new(HostConfig::default()).unwrap();
    let mut worst = Duration::ZERO;
    for _ in 0..20 {
        let (_, r, took) = tick_once(instance(&host, "spin", 1), TICK_BUDGET);
        assert_eq!(
            r,
            Err(LawError::Deadline {
                budget: TICK_BUDGET
            })
        );
        assert!(took >= TICK_BUDGET, "stopped early, after {took:?}");
        worst = worst.max(took - TICK_BUDGET);
    }
    println!("Sine deadline overshoot, worst of 20 at a 2.5 ms budget: {worst:?}");
    assert!(
        worst <= 2 * HostConfig::default().epoch_tick,
        "overshoot {worst:?}"
    );
}

/// The law check's clock: the thread's CPU time, with the check's 1 s
/// real-time backstop.
const CHECK_CLOCK: DeadlineClock = DeadlineClock::ThreadCpu {
    wall_backstop: Duration::from_secs(1),
};

/// On the thread CPU clock (the law check's, decided by Kevin, 2026-12-05) a
/// law that works past its budget is still stopped at the budget, not at the
/// real-time backstop, and stays stopped.
#[test]
fn on_the_thread_cpu_clock_a_busy_sine_law_is_still_stopped_at_its_budget() {
    let host = LawHost::new(HostConfig::default()).unwrap();
    let mut law = instance(&host, "spin", 1);
    assert_eq!(
        law.deadline_clock(),
        DeadlineClock::Wall,
        "a new instance is on real time"
    );
    law.set_deadline_clock(CHECK_CLOCK);
    let (law, r, took) = tick_once(law, TICK_BUDGET);
    assert_eq!(
        r,
        Err(LawError::Deadline {
            budget: TICK_BUDGET
        }),
        "stopped on its CPU budget, not the backstop"
    );
    assert!(
        took >= TICK_BUDGET && took < Duration::from_secs(1),
        "{took:?}"
    );
    assert!(law.is_poisoned());
}

#[cfg(unix)]
mod paused {
    use super::*;
    use std::sync::atomic::{AtomicBool, AtomicU32, Ordering};
    use std::sync::Arc;

    /// How long each pause holds the law's thread off the CPU.
    const PAUSE: Duration = Duration::from_millis(3);
    /// How long the thread runs between pauses, from the end of one (however
    /// late the sleep wakes) to the next.
    const RUN: Duration = Duration::from_micros(400);
    /// Whether the thread is held in a pause.
    static HELD: AtomicBool = AtomicBool::new(false);
    /// The pauses the thread has taken.
    static TAKEN: AtomicU32 = AtomicU32::new(0);
    /// The CPU time the law's tick works for: half its 2.5 ms budget, and three
    /// times what the thread runs between pauses, so several land in it.
    const WORK_CPU_S: f64 = 1.2e-3;
    /// The pauses one tick is given. Delivering a pause costs the thread CPU
    /// time of its own, which the thread clock is right to charge, so the
    /// count is bounded: four hold the tick for 12 ms of real time against its
    /// 2.5 ms budget, and their delivery stays well inside the half of the
    /// budget the work leaves. Unbounded, a tick a busy host stretched took a
    /// fifth pause, and the work with five deliveries reached the budget.
    const PAUSES: u32 = 4;
    /// The pauses that must land in a tick for it to show the thread clock
    /// leaving a hold uncharged. One can land before the call's deadline is
    /// set, so a tick with one pause may never have been held inside the call.
    const LANDED: u32 = 2;
    /// How long ticks are taken on one clock before the test gives up on a
    /// host that yields none it can judge.
    const TRY_FOR: Duration = Duration::from_secs(20);
    /// A tick held longer than this is not judged: the thread clock's own
    /// real-time backstop (`CHECK_CLOCK`, 1 s) would be near.
    const TOO_LONG: Duration = Duration::from_millis(500);

    extern "C" fn hold(_: libc::c_int) {
        let ts = libc::timespec {
            tv_sec: 0,
            tv_nsec: PAUSE.as_nanos() as libc::c_long,
        };
        // SAFETY: nanosleep is async-signal-safe; `ts` is valid.
        unsafe { libc::nanosleep(&ts, std::ptr::null_mut()) };
        TAKEN.fetch_add(1, Ordering::SeqCst);
        HELD.store(false, Ordering::SeqCst);
    }

    fn thread_cpu_s() -> f64 {
        let mut ts = libc::timespec {
            tv_sec: 0,
            tv_nsec: 0,
        };
        // SAFETY: `ts` is a valid, writable timespec.
        unsafe { libc::clock_gettime(libc::CLOCK_THREAD_CPUTIME_ID, &mut ts) };
        ts.tv_sec as f64 + ts.tv_nsec as f64 * 1e-9
    }

    struct Thread(libc::pthread_t);
    // SAFETY: a pthread_t is an id; it is only passed to pthread_kill.
    unsafe impl Send for Thread {}

    /// One paused tick: its result, its real time, the pauses that landed in
    /// it and the CPU time the thread clock charged the calling thread for it.
    struct Paused {
        law: SineLawInstance,
        r: Result<f64, LawError>,
        took: Duration,
        pauses: u32,
        cpu_s: f64,
    }

    /// Engage `law`, then one tick against a response 1 dB low with the
    /// calling thread paused for `PAUSE`, then let run for `RUN`, `PAUSES`
    /// times from the moment the tick is called.
    fn paused_tick(mut law: SineLawInstance, budget: Duration) -> Paused {
        // SAFETY: installs a handler that only sleeps; SA_RESTART so a pause
        // does not fail an interrupted system call.
        unsafe {
            let mut sa: libc::sigaction = std::mem::zeroed();
            sa.sa_sigaction = hold as extern "C" fn(libc::c_int) as libc::sighandler_t;
            sa.sa_flags = libc::SA_RESTART;
            libc::sigemptyset(&mut sa.sa_mask);
            libc::sigaction(libc::SIGUSR1, &sa, std::ptr::null_mut());
        }
        let e = law.engage(&inputs(0, 0.0, 0.0), BUDGET).unwrap();
        // SAFETY: pthread_self has no preconditions.
        let me = Thread(unsafe { libc::pthread_self() });
        let ready = Arc::new(AtomicBool::new(false));
        let go = Arc::new(AtomicBool::new(false));
        let stop = Arc::new(AtomicBool::new(false));
        let (up, g, s) = (ready.clone(), go.clone(), stop.clone());
        let pauser = std::thread::spawn(move || {
            let me = me;
            up.store(true, Ordering::SeqCst);
            while !g.load(Ordering::SeqCst) {
                std::hint::spin_loop();
            }
            // Each pause is sent once the last has ended and the thread has run
            // for `RUN`, timed by spinning: a sleep on a busy host wakes late.
            for _ in 0..PAUSES {
                if s.load(Ordering::SeqCst) {
                    break;
                }
                HELD.store(true, Ordering::SeqCst);
                // SAFETY: the target thread is alive until this thread is joined.
                unsafe { libc::pthread_kill(me.0, libc::SIGUSR1) };
                while HELD.load(Ordering::SeqCst) && !s.load(Ordering::SeqCst) {
                    std::hint::spin_loop();
                }
                let t = Instant::now();
                while t.elapsed() < RUN && !s.load(Ordering::SeqCst) {
                    std::hint::spin_loop();
                }
            }
        });
        // The tick starts once the pausing thread runs: on a busy host a thread
        // just made may not get a CPU before a tick of a millisecond is over.
        while !ready.load(Ordering::SeqCst) {
            std::thread::yield_now();
        }
        let (taken, cpu0) = (TAKEN.load(Ordering::SeqCst), thread_cpu_s());
        let t0 = Instant::now();
        go.store(true, Ordering::SeqCst);
        let r = law
            .tick(&inputs(1, 10f64.powf(-1.0 / 20.0), e.drive), budget)
            .map(|o| o.drive);
        let took = t0.elapsed();
        let cpu_s = thread_cpu_s() - cpu0;
        let pauses = TAKEN.load(Ordering::SeqCst) - taken;
        stop.store(true, Ordering::SeqCst);
        pauser.join().unwrap();
        Paused {
            law,
            r,
            took,
            pauses,
            cpu_s,
        }
    }

    /// The fixture's `work` count whose tick takes about `WORK_CPU_S` of CPU
    /// time on this machine (median of five, unpaused).
    fn work_for(host: &LawHost) -> i64 {
        let mut law = instance(host, "work", 1000);
        let e = law.engage(&inputs(0, 0.0, 0.0), BUDGET).unwrap();
        let mut each: Vec<f64> = (1..=5)
            .map(|k| {
                let t0 = thread_cpu_s();
                law.tick(&inputs(k, 1.0, e.drive), BUDGET).unwrap();
                thread_cpu_s() - t0
            })
            .collect();
        each.sort_by(f64::total_cmp);
        ((1000.0 * WORK_CPU_S / each[2]).round() as i64).clamp(1, 100_000)
    }

    /// What one paused tick did, for a failure's message.
    fn said(p: &Paused) -> String {
        format!(
            "{:?} after {:?}, {} pauses, {:.2} ms of CPU time",
            p.r,
            p.took,
            p.pauses,
            p.cpu_s * 1e3
        )
    }

    /// Give up when `start` is `TRY_FOR` ago, naming the last ticks taken.
    fn still_trying(start: Instant, seen: &mut Vec<String>, p: &Paused, what: &str) {
        seen.push(said(p));
        if seen.len() > 8 {
            seen.remove(0);
        }
        assert!(
            start.elapsed() < TRY_FOR,
            "{what} in {TRY_FOR:?}; the last ticks: {seen:#?}"
        );
    }

    /// On the thread CPU clock a law held off the CPU by its host is not
    /// charged for the hold: its tick, about 1.2 ms of work against a 2.5 ms
    /// budget, answers though 3 ms pauses after every 0.4 ms it runs stretch
    /// it well past 2.5 ms of real time. The same law, paused the same way on
    /// the real-time clock, is stopped: the premise that the pauses land in
    /// the call.
    ///
    /// The pauses come from another thread, and the host shares its CPUs with
    /// whatever else runs (a hosted CI runner has three cores), so one tick may
    /// say nothing about a clock: the pauses can miss the call, and the host
    /// can give the work more CPU time than the budget, which the thread clock
    /// is right to stop it for. Ticks are taken until one can be judged, for
    /// up to `TRY_FOR`, and every tick whose CPU time the thread clock itself
    /// reads below the budget must answer.
    #[test]
    fn on_the_thread_cpu_clock_a_paused_sine_law_is_not_charged_for_the_pause() {
        let host = LawHost::new(HostConfig::default()).unwrap();
        let n = work_for(&host);
        let budget_s = TICK_BUDGET.as_secs_f64();
        let late = Err(LawError::Deadline {
            budget: TICK_BUDGET,
        });

        // The premise: on real time a tick is stopped though a pause landed in
        // it and its work stayed inside the budget of CPU time.
        let (start, mut seen) = (Instant::now(), Vec::new());
        loop {
            let p = paused_tick(instance(&host, "work", n), TICK_BUDGET);
            if p.r == late && p.pauses >= 1 && p.cpu_s < budget_s {
                break;
            }
            still_trying(
                start,
                &mut seen,
                &p,
                "premise: no tick paused on real time ran late with its work inside the budget",
            );
        }

        let (start, mut seen) = (Instant::now(), Vec::new());
        let law = loop {
            let mut cpu = instance(&host, "work", n);
            cpu.set_deadline_clock(CHECK_CLOCK);
            let p = paused_tick(cpu, TICK_BUDGET);
            if p.cpu_s < budget_s && p.took < TOO_LONG {
                assert!(p.r.is_ok(), "charged for the pauses: {}", said(&p));
                // At most one pause can land before the call's deadline is set,
                // so with `LANDED` of them the call itself was held, and it ran
                // for more than its budget of real time.
                if p.pauses >= LANDED && p.took > TICK_BUDGET + PAUSE {
                    break p.law;
                }
            }
            still_trying(
                start,
                &mut seen,
                &p,
                "no tick on the thread CPU clock was held past its budget of real time with its \
                 work inside the budget",
            );
        };
        assert!(!law.is_poisoned());
    }
}
