//! Sine's pre-run checks: the profile breaks the test steps or sweeps across, with
//! the arrival the identification predicts at each, and the drive the
//! identification predicts at full level against the drive ceiling.

use super::random::{headroom_check, sig};
use super::{rnd, words, Check, Severity};
use hertzforge_sine::service::engine::TARGET_JUMP_DB;
use hertzforge_sine::SineProfile;
use serde_json::{json, Value};

/// The identification as the checks read it: its lines, `|H|` on them (control
/// unit peak per volt peak) and whether the controller trusts each.
#[derive(Debug, Clone, Copy)]
pub struct Identified<'a> {
    pub freqs: &'a [f64],
    pub gain: &'a [f64],
    pub trusted: &'a [bool],
}

impl Identified<'_> {
    /// `|H|` at `f`, interpolated on log axes between the two lines either side;
    /// `None` outside the lines or where either line is not trusted.
    pub fn gain_at(&self, f: f64) -> Option<f64> {
        let n = self
            .freqs
            .len()
            .min(self.gain.len())
            .min(self.trusted.len());
        if n == 0 || !(f.is_finite() && f > 0.0) {
            return None;
        }
        let p = self.freqs[..n].partition_point(|&x| x < f);
        if p < n && (self.freqs[p] - f).abs() <= 1e-9 * f.max(1.0) {
            return (self.trusted[p] && self.gain[p] > 0.0).then_some(self.gain[p]);
        }
        if p == 0 || p >= n {
            return None;
        }
        let (a, b) = (p - 1, p);
        if !(self.trusted[a] && self.trusted[b] && self.gain[a] > 0.0 && self.gain[b] > 0.0) {
            return None;
        }
        let (fa, fb) = (self.freqs[a].max(1e-12), self.freqs[b]);
        let t = (f / fa).ln() / (fb / fa).ln();
        Some((self.gain[a].ln() * (1.0 - t) + self.gain[b].ln() * t).exp())
    }
}

/// The moves between frequencies a test makes from one control tick to the next
/// that change the profile's target by more than the controller's jump threshold,
/// in the order it first makes them: a step test's steps, or a sweep's ticks
/// (`tick_s` apart, the run's realized tick, from its start the way it first
/// sweeps, then back across the band when it sweeps more than once). A dwell and a
/// resonance search make none the check reads (a search holds its drive).
///
/// A sweep is not walked tick by tick. Between two of the profile's rows the
/// target is a power of frequency, so a tick changes it most at the segment's
/// lower end, and a sharp change happens only where the sweep crosses a row; the
/// ticks either side of each row, each band edge and the start are every move
/// that can change it by more than the threshold, however long the sweep.
pub fn transitions(
    profile: &SineProfile,
    test: &crate::sine::config::WireTest,
    total_sweeps: Option<u64>,
    tick_s: f64,
) -> Vec<(f64, f64)> {
    use crate::sine::config::WireTest;
    use hertzforge_sine::scheduler::{StepSine, StepSineConfig};
    let jumps = |a: f64, b: f64| match (profile.target_accel_g_pk(a), profile.target_accel_g_pk(b))
    {
        (Some(ta), Some(tb)) if ta > 0.0 && tb > 0.0 => {
            (20.0 * (tb / ta).log10()).abs() > TARGET_JUMP_DB
        }
        _ => false,
    };
    match test {
        WireTest::Step {
            band,
            steps_per_octave,
            spacing,
            dwell,
        } => StepSine::new(StepSineConfig {
            band: *band,
            steps_per_octave: *steps_per_octave,
            spacing: *spacing,
            dwell: *dwell,
        })
        .map(|s| {
            s.ladder()
                .windows(2)
                .map(|w| (w[0], w[1]))
                .filter(|&(a, b)| jumps(a, b))
                .collect()
        })
        .unwrap_or_default(),
        WireTest::Sweep {
            band,
            rate,
            start_hz,
            direction,
            path,
            ..
        } => {
            let up = matches!(direction, hertzforge_sine::SweepDirection::Up);
            let from = start_hz.unwrap_or(if up { band.0 } else { band.1 });
            let mut points: Vec<f64> = profile.rows.iter().map(|r| r.freq_hz).collect();
            points.extend([band.0, band.1, from]);
            let mut out = Vec::new();
            let mut pass = |from: f64, up: bool| {
                for m in sweep_moves(*band, *rate, from, up, tick_s, &points) {
                    if jumps(m.0, m.1) && !out.contains(&m) {
                        out.push(m);
                    }
                }
            };
            pass(from, up);
            if total_sweeps != Some(1) {
                if path.only().is_none() {
                    pass(if up { band.1 } else { band.0 }, !up);
                }
                pass(if up { band.0 } else { band.1 }, up);
            }
            out
        }
        WireTest::Dwell { .. } | WireTest::Rstd { .. } => Vec::new(),
    }
}

/// One pass of a sweep's ticks in closed form: tick `k` at `from * exp(k step)`
/// (a logarithmic sweep, `step` in nepers a tick) or `from + k step` (a linear
/// one, Hz a tick), `step` signed by the direction.
struct Ticks {
    from: f64,
    step: f64,
    log: bool,
}

impl Ticks {
    /// Tick `k`'s frequency, Hz.
    fn freq(&self, k: f64) -> f64 {
        if self.log {
            self.from * (k * self.step).exp()
        } else {
            self.from + k * self.step
        }
    }

    /// The (fractional) tick at which the pass reaches `f`.
    fn to(&self, f: f64) -> f64 {
        if self.log {
            (f / self.from).ln() / self.step
        } else {
            (f - self.from) / self.step
        }
    }
}

/// The tick-to-tick moves of one pass of a sweep, from `from` to the band's end
/// the way it moves, that start at the tick before, at or after the tick that
/// passes each of `points`; in the order the pass makes them. The ticks are the
/// sweep's own law in closed form (`f0 * 2^(r t / 60)` or `f0 + r t` at
/// `t = k tick_s`), so nothing is stored per tick; the pass's last move lands on
/// the band's edge, as the scheduler's does.
fn sweep_moves(
    band: (f64, f64),
    rate: hertzforge_sine::SweepRate,
    from: f64,
    up: bool,
    tick_s: f64,
    points: &[f64],
) -> Vec<(f64, f64)> {
    use hertzforge_sine::SweepRate;
    let from = from.clamp(band.0, band.1);
    let end = if up { band.1 } else { band.0 };
    let sign = if up { 1.0 } else { -1.0 };
    let ticks = match rate {
        SweepRate::LogOctPerMin(r) => Ticks {
            from,
            step: sign * r.abs() / 60.0 * tick_s * std::f64::consts::LN_2,
            log: true,
        },
        SweepRate::LinearHzPerSec(r) => Ticks {
            from,
            step: sign * r.abs() * tick_s,
            log: false,
        },
    };
    let last = ticks.to(end);
    if !(last.is_finite() && last > 0.0 && from > 0.0) {
        return Vec::new();
    }
    // The last tick inside the band; the move after it lands on the edge.
    let last = last.ceil() - 1.0;
    let at = |k: f64| if k > last { end } else { ticks.freq(k) };
    let mut ks: Vec<f64> = Vec::new();
    for &p in points {
        let t = ticks.to(p);
        if !(t.is_finite() && (0.0..=last + 1.0).contains(&t)) {
            continue;
        }
        let k = t.floor();
        for j in [k - 1.0, k, k + 1.0] {
            if (0.0..=last).contains(&j) && !ks.contains(&j) {
                ks.push(j);
            }
        }
    }
    ks.sort_by(f64::total_cmp);
    ks.into_iter()
        .map(|k| (at(k), at(k + 1.0)))
        .filter(|(a, b)| a != b)
        .collect()
}

/// `target_jump`: every move between two frequencies where the profile's target
/// changes by more than the controller's jump threshold (a step across a table
/// break, a sweep across a change of quantity). On such a move the controller
/// scales the drive by the targets' ratio and re-opens the settle window, so what
/// reaches the article first is off the new target by the plant's own change in
/// gain between the two frequencies; the identification predicts it. A warning
/// when that arrival is over the alarm band's upper side, or when the
/// identification does not cover either frequency (the arrival cannot be
/// predicted); otherwise each break is named for information. A test with no such
/// move gets one finding that says so.
pub fn target_jumps(profile: &SineProfile, moves: &[(f64, f64)], id: &Identified<'_>) -> Check {
    let mut rows: Vec<Value> = Vec::new();
    // Each sentence with how much it matters, to name the largest first.
    let mut warn: Vec<(f64, String)> = Vec::new();
    let mut info: Vec<(f64, String)> = Vec::new();
    for &(a, b) in moves {
        let (Some(ta), Some(tb)) = (profile.target_accel_g_pk(a), profile.target_accel_g_pk(b))
        else {
            continue;
        };
        if !(ta > 0.0 && tb > 0.0) {
            continue;
        }
        let jump_db = 20.0 * (tb / ta).log10();
        if jump_db.abs() <= TARGET_JUMP_DB {
            continue;
        }
        let alarm_hi_db = profile
            .alarm_bounds(b)
            .map_or(f64::NAN, |(_, hi)| 20.0 * (hi / tb).log10());
        let arrival_db = match (id.gain_at(a), id.gain_at(b)) {
            (Some(ga), Some(gb)) => Some(20.0 * (gb / ga).log10()),
            _ => None,
        };
        rows.push(json!({
            "from_hz": rnd(a, 2), "to_hz": rnd(b, 2), "target_change_db": rnd(jump_db, 1),
            "arrival_db": arrival_db.map_or(Value::Null, |x| rnd(x, 1)),
            "alarm_db": rnd(alarm_hi_db, 1),
        }));
        let at = if (b - a).abs() < 1e-3 * b {
            format!("at {} Hz", words(b, 2))
        } else {
            format!("from {} to {} Hz", words(a, 2), words(b, 2))
        };
        let change = format!(
            "the target {} {} dB {at}",
            if jump_db < 0.0 { "falls" } else { "rises" },
            words(jump_db.abs(), 1)
        );
        match arrival_db {
            None => warn.push((
                f64::INFINITY,
                format!(
                    "{change}, and the identification does not cover it, so how far off the new \
                     target the drive arrives cannot be predicted"
                ),
            )),
            Some(x) if x > alarm_hi_db => warn.push((
                x,
                format!(
                    "{change}; with the drive scaled by the targets' ratio, the response is \
                     predicted to arrive {} dB over the new target, past the alarm band's {} dB, \
                     until the controller corrects it",
                    words(x, 1),
                    words(alarm_hi_db, 1)
                ),
            )),
            Some(x) => info.push((
                jump_db.abs(),
                format!(
                    "{change}; the drive is scaled by the targets' ratio and is predicted to \
                     arrive within {} dB of the new target",
                    words(x.abs().max(0.05), 1)
                ),
            )),
        }
    }
    let values = json!({"jump_threshold_db": rnd(TARGET_JUMP_DB, 1), "jumps": rows});
    if rows_len(&values) == 0 {
        return Check::new(
            "target_jump",
            Severity::Info,
            format!(
                "The target changes by no more than {} dB between any two frequencies the test \
                 moves between.",
                words(TARGET_JUMP_DB, 1)
            ),
            values,
        );
    }
    let severity = if warn.is_empty() {
        Severity::Info
    } else {
        Severity::Warning
    };
    // Stable sorts: equal keys keep the test's order.
    warn.sort_by(|a, b| b.0.total_cmp(&a.0));
    info.sort_by(|a, b| b.0.total_cmp(&a.0));
    let all: Vec<&String> = warn.iter().chain(&info).map(|(_, s)| s).collect();
    let mut sentences: Vec<String> = all.iter().take(NAMED).map(|s| capital(s) + ".").collect();
    let more = all.len().saturating_sub(NAMED);
    if more > 0 {
        let more_warn = warn.len().saturating_sub(NAMED);
        sentences.push(format!(
            "{more} more move{} change{} the target by more than {} dB{}.",
            if more == 1 { "" } else { "s" },
            if more == 1 { "s" } else { "" },
            words(TARGET_JUMP_DB, 1),
            if more_warn > 0 {
                format!(", {more_warn} of them predicted past the alarm band")
            } else {
                String::new()
            }
        ));
    }
    Check::new("target_jump", severity, sentences.join(" "), values)
}

/// The moves the finding names in words, at most (warnings first).
const NAMED: usize = 3;

fn rows_len(v: &Value) -> usize {
    v["jumps"].as_array().map_or(0, Vec::len)
}

/// `drive_headroom`: the largest drive peak the identification predicts at full
/// level over the test's band (the target over the identified gain, on the lines
/// the controller trusts), against the drive ceiling.
pub fn drive_headroom(
    profile: &SineProfile,
    band: (f64, f64),
    id: &Identified<'_>,
    drive_vpk_ceiling: f64,
) -> Check {
    let n = id.freqs.len().min(id.gain.len()).min(id.trusted.len());
    let mut freqs: Vec<f64> = (0..n)
        .map(|k| id.freqs[k])
        .filter(|&f| f >= band.0 && f <= band.1)
        .collect();
    freqs.push(band.0);
    freqs.push(band.1);
    let (mut worst, mut at) = (0.0f64, f64::NAN);
    for f in freqs {
        let (Some(t), Some(g)) = (profile.target_accel_g_pk(f), id.gain_at(f)) else {
            continue;
        };
        let d = t / g;
        if d.is_finite() && d > worst {
            worst = d;
            at = f;
        }
    }
    let mut c = headroom_check(worst, drive_vpk_ceiling, "V pk");
    c.values.insert("at_hz".into(), rnd(at, 2));
    if worst > 0.0 && at.is_finite() {
        c.message = c.message.replacen(
            &format!("drive of {} V pk", sig(worst)),
            &format!("drive of {} V pk (at {} Hz)", sig(worst), words(at, 1)),
            1,
        );
    }
    c
}

/// The checks of a Sine run whose identification is done: the moves its test
/// makes across the profile at the run's realized tick (`tick_s`), and the drive at
/// full level, read on the service's
/// identification.
pub fn for_run(
    svc: &hertzforge_sine::SineService,
    cfg: &crate::sine::config::WireSine,
    tick_s: f64,
) -> Vec<Check> {
    let empty = hertzforge_sine::service::report::FrfDisplay {
        freqs: Vec::new(),
        h_mag: Vec::new(),
        coherence: Vec::new(),
        trusted: Vec::new(),
    };
    let frf = svc.frf().unwrap_or(&empty);
    let id = Identified {
        freqs: &frf.freqs,
        gain: &frf.h_mag,
        trusted: &frf.trusted,
    };
    let moves = transitions(&cfg.profile, &cfg.test, cfg.total_sweeps(), tick_s);
    let mut headroom = drive_headroom(&cfg.profile, cfg.test.band(), &id, cfg.drive_vpk_ceiling);
    // The prediction says nothing of a band's start the burst did not drive, so the check
    // says so, in the words the setup's own warning has.
    if let Some((from, words)) = cfg.under_identification() {
        headroom.severity = Severity::Warning;
        headroom.message = format!("{words} {}", headroom.message);
        headroom
            .values
            .insert("identified_from_hz".into(), rnd(from, 3));
    }
    let mut checks = vec![target_jumps(&cfg.profile, &moves, &id), headroom];
    checks.extend(svc.rungs_under_step().as_ref().and_then(drive_resolution));
    checks
}

/// `drive_resolution`: a warning when a rung of the schedule needs a drive under
/// one step of the output somewhere in the band, at the identified gain. The
/// output cannot make it there: a sweep reaching it stops on the abort band, and a
/// move down to the rung is refused. Nothing when every rung is over it, or when
/// the station reports no step (the simulator).
pub fn drive_resolution(under: &hertzforge_sine::service::RungsUnderStep) -> Option<Check> {
    let worst = under
        .rungs
        .iter()
        .max_by(|a, b| a.level_db.total_cmp(&b.level_db))?;
    let levels: Vec<String> = under.rungs.iter().map(|r| words(r.level_db, 1)).collect();
    let at = if under.rungs.len() == 1 {
        format!("the {} dB level", levels[0])
    } else {
        format!("the levels {} dB", levels.join(", "))
    };
    Some(Check::new(
        "drive_resolution",
        Severity::Warning,
        format!(
            "At {at} the identification predicts a drive of about {} pk at {} Hz (at {} dB), \
             under one step of the output ({}): the output cannot make it, so the run will \
             stop there. Lower the amplifier's gain so the drive is larger, or end the band \
             lower.",
            volts(worst.drive_vpk),
            words(worst.at_hz, 1),
            words(worst.level_db, 1),
            volts(under.step_v)
        ),
        json!({
            "step": rnd(under.step_v, 9),
            "levels_db": under.rungs.iter().map(|r| r.level_db).collect::<Vec<_>>(),
            "predicted": rnd(worst.drive_vpk, 9),
            "at_hz": rnd(worst.at_hz, 2),
            "unit": "V pk"
        }),
    ))
}

/// Volts for a sentence, in microvolts under a millivolt: an output step is 305 uV.
fn volts(v: f64) -> String {
    if v.abs() < 1e-3 {
        format!("{} uV", sig(v * 1e6))
    } else {
        format!("{} V", sig(v))
    }
}

fn capital(s: &str) -> String {
    let mut c = s.chars();
    match c.next() {
        Some(f) => f.to_uppercase().collect::<String>() + c.as_str(),
        None => String::new(),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::sine::config::WireTest;
    use hertzforge_sine::scheduler::StepSpacing;
    use hertzforge_sine::SweepPath;
    use hertzforge_sine::{DwellFor, ProfileRow};

    /// MIL-STD-810H Table 528.1-I as a bench test ran it: displacement 0.06 in pk-pk to
    /// 15.49 Hz, 0.04 to 25.49, 0.02 to 33.
    fn table_528() -> SineProfile {
        let mut p = SineProfile::new("Table 528.1-I");
        for (f, d) in [
            (4.0, 0.06),
            (15.49, 0.06),
            (15.5, 0.04),
            (25.49, 0.04),
            (25.5, 0.02),
            (33.0, 0.02),
        ] {
            p.push(ProfileRow::displacement(f, d));
        }
        p.global_alarm_db = (1.5, 1.5);
        p.global_abort_db = (3.0, 3.0);
        p
    }

    /// The bench's step test: 4 to 33 Hz, linear, 9.52 steps an octave (1 Hz steps).
    fn steps() -> WireTest {
        WireTest::Step {
            band: (4.0, 33.0),
            steps_per_octave: 9.52,
            spacing: StepSpacing::Linear,
            dwell: Some(DwellFor::Seconds(15.0)),
        }
    }

    /// A gain on 0.25 Hz lines from 2 to 40 Hz, every line trusted.
    fn identified(gain: impl Fn(f64) -> f64) -> (Vec<f64>, Vec<f64>, Vec<bool>) {
        let f: Vec<f64> = (8..=160).map(|k| k as f64 * 0.25).collect();
        let g = f.iter().map(|&x| gain(x)).collect();
        let t = vec![true; f.len()];
        (f, g, t)
    }

    /// On the bench, the step from 25 to 26 Hz crosses the table's break where the
    /// displacement halves, so the target falls 5.3 dB in one step. The check names
    /// that break and the one at 15.5 Hz, and on a shaker whose gain changes little
    /// across them predicts the scaled drive arrives near the new target. On the
    /// same shaker the 1 Hz steps below 12 Hz also move a constant-displacement
    /// target by more than the threshold, where the gain moves with the target: the
    /// drive scaled by the targets' ratio is predicted to arrive up to 3.9 dB over,
    /// past the alarm band, and the check warns.
    #[test]
    fn the_table_break_the_step_test_crosses_is_named() {
        let p = table_528();
        let moves = transitions(&p, &steps(), None, 0.02);
        assert!(moves.contains(&(25.0, 26.0)), "{moves:?}");
        // The bench's gain: about 22 g/V at 21 Hz rising as f^2.
        let (f, g, t) = identified(|x| 22.0 * (x / 21.0).powi(2));
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        assert_eq!(c.code, "target_jump");
        let jumps = c.values["jumps"].as_array().unwrap();
        let at = |a: f64| {
            jumps
                .iter()
                .find(|j| j["from_hz"].as_f64() == Some(a))
                .unwrap_or_else(|| panic!("no jump from {a}: {jumps:?}"))
        };
        let j = at(25.0);
        assert_eq!(j["to_hz"], 26);
        // (0.02 / 0.04) * (26 / 25)^2 = 0.5408: -5.3 dB, the bench's 5.3 dB over target.
        assert_eq!(j["target_change_db"], -5.3);
        // 40 log10(26 / 25) = 0.68 dB of the plant's own change.
        assert_eq!(j["arrival_db"], 0.7);
        assert_eq!(at(15.0)["target_change_db"], -2.4);
        // 40 log10(5 / 4) = 3.88 dB, over the 1.5 dB alarm.
        assert_eq!(at(4.0)["arrival_db"], 3.9);
        assert_eq!(jumps.len(), 14, "{jumps:?}");
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        assert!(
            c.message.contains("rises 3.9 dB from 4.00 to 5.00 Hz"),
            "{}",
            c.message
        );
        assert!(c.message.contains("11 more moves"), "{}", c.message);
    }

    /// With the low steps left out (12 to 33 Hz), what is left is the two breaks and
    /// three steps just over the threshold, all predicted inside the alarm band:
    /// information.
    #[test]
    fn the_breaks_alone_on_a_smooth_plant_are_information() {
        let p = table_528();
        let moves: Vec<(f64, f64)> = transitions(&p, &steps(), None, 0.02)
            .into_iter()
            .filter(|&(a, _)| a >= 12.0)
            .collect();
        let (f, g, t) = identified(|x| 22.0 * (x / 21.0).powi(2));
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        let jumps = c.values["jumps"].as_array().unwrap();
        assert_eq!(jumps.len(), 6, "{jumps:?}");
        assert_eq!(c.severity, Severity::Info, "{}", c.message);
        assert!(
            c.message.contains("falls 5.3 dB from 25.00 to 26.00 Hz"),
            "{}",
            c.message
        );
    }

    /// The same break on a plant with a sharp mode just above it: the scaled drive
    /// still arrives far over the new target, and the check warns.
    #[test]
    fn a_break_beside_a_resonance_is_a_warning() {
        let p = table_528();
        let moves = transitions(&p, &steps(), None, 0.02);
        let (f, g, t) = identified(|x| {
            let r = x / 26.0;
            10.0 / ((1.0 - r * r).powi(2) + (r / 20.0).powi(2)).sqrt()
        });
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        assert!(
            c.message
                .contains("from 25.00 to 26.00 Hz; with the drive scaled"),
            "{}",
            c.message
        );
    }

    #[test]
    fn a_break_the_identification_does_not_cover_is_a_warning() {
        let p = table_528();
        let moves: Vec<(f64, f64)> = transitions(&p, &steps(), None, 0.02)
            .into_iter()
            .filter(|&(a, _)| a >= 12.0)
            .collect();
        let (f, g, mut t) = identified(|x| 22.0 * (x / 21.0).powi(2));
        for (tr, &fr) in t.iter_mut().zip(&f) {
            if fr > 24.0 && fr < 27.0 {
                *tr = false;
            }
        }
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        assert!(c.message.contains("cannot be predicted"), "{}", c.message);
    }

    #[test]
    fn a_profile_with_no_break_says_so() {
        let mut p = SineProfile::new("flat");
        p.push(ProfileRow::accel(4.0, 1.0));
        p.push(ProfileRow::accel(33.0, 1.0));
        let moves = transitions(&p, &steps(), None, 0.02);
        let (f, g, t) = identified(|_| 10.0);
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        assert_eq!(c.severity, Severity::Info);
        assert_eq!(c.values["jumps"], json!([]));
    }

    #[test]
    fn a_sweep_crosses_each_break_in_a_few_ticks() {
        let p = table_528();
        let sweep = WireTest::Sweep {
            band: (4.0, 33.0),
            rate: hertzforge_sine::SweepRate::LogOctPerMin(1.0),
            start_hz: None,
            direction: hertzforge_sine::SweepDirection::Up,
            path: SweepPath::UpDown,
            sweeps: Some(1),
            duration_s: None,
        };
        let moves = transitions(&p, &sweep, Some(1), 0.02);
        let (f, g, t) = identified(|x| 22.0 * (x / 21.0).powi(2));
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        // The rows are joined on log-log axes, so along most of the band a tick
        // moves the target a few hundredths of a dB; but each break is 0.01 Hz
        // wide, and at 1 octave a minute a 20 ms tick moves 0.004 to 0.006 Hz
        // there: the sweep crosses each break in two or three ticks, two of them
        // over the threshold. On this plant the drive scaled at each arrives on
        // target.
        assert_eq!(moves.len(), 4, "{moves:?}");
        assert!(
            moves
                .iter()
                .all(|&(a, _)| (15.48..15.5).contains(&a) || (25.48..25.5).contains(&a)),
            "{moves:?}"
        );
        let jumps = c.values["jumps"].as_array().unwrap();
        assert_eq!(jumps[3]["target_change_db"], -3.5, "{jumps:?}");
        assert_eq!(c.severity, Severity::Info, "{}", c.message);
    }

    /// Swept once, only the way it sweeps; swept again, back as well.
    #[test]
    fn a_sweep_back_crosses_the_breaks_the_other_way() {
        let p = table_528();
        let sweep = |path| WireTest::Sweep {
            band: (4.0, 33.0),
            rate: hertzforge_sine::SweepRate::LogOctPerMin(1.0),
            start_hz: None,
            direction: hertzforge_sine::SweepDirection::Up,
            path,
            sweeps: None,
            duration_s: None,
        };
        let once = transitions(&p, &sweep(SweepPath::UpDown), Some(1), 0.02);
        let twice = transitions(&p, &sweep(SweepPath::UpDown), Some(2), 0.02);
        assert!(once.iter().all(|&(a, b)| b > a), "{once:?}");
        assert!(twice.len() > once.len(), "{twice:?}");
        assert!(twice.iter().any(|&(a, b)| b < a), "{twice:?}");
        // Every sweep up: there is no way back to cross them on.
        let up = transitions(&p, &sweep(SweepPath::EveryUp), Some(2), 0.02);
        assert_eq!(up, once);
    }

    /// A slow linear sweep over a wide band makes about ten million ticks a pass:
    /// 0.1 Hz/s from 5 to 2000 Hz on a 2 ms tick. The break at 1000 Hz, where the
    /// target doubles, is still found, both ways, and quickly.
    #[test]
    fn a_long_slow_sweep_is_read_to_its_end() {
        let mut p = SineProfile::new("long");
        p.push(ProfileRow::velocity(
            5.0,
            hertzforge_sine::profile::velocity_ips_pk_from_accel(1.0, 1000.0),
        ));
        p.push(ProfileRow::accel(1000.0, 2.0));
        p.push(ProfileRow::accel(2000.0, 2.0));
        let sweep = WireTest::Sweep {
            band: (5.0, 2000.0),
            rate: hertzforge_sine::SweepRate::LinearHzPerSec(0.1),
            start_hz: None,
            direction: hertzforge_sine::SweepDirection::Up,
            path: SweepPath::UpDown,
            sweeps: Some(2),
            duration_s: None,
        };
        let t0 = std::time::Instant::now();
        let moves = transitions(&p, &sweep, Some(2), 0.002);
        let took = t0.elapsed();
        assert_eq!(moves.len(), 2, "{moves:?}");
        let (a, b) = moves[0];
        assert!(a < 1000.0 && b >= 1000.0 && b - a < 0.001, "{moves:?}");
        let (a, b) = moves[1];
        assert!(a >= 1000.0 && b < 1000.0, "{moves:?}");
        let (f, g, t) = identified(|_| 10.0);
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let c = target_jumps(&p, &moves, &id);
        assert_eq!(c.values["jumps"][0]["target_change_db"], 6.0, "{c:?}");
        assert!(
            took < std::time::Duration::from_millis(50),
            "the sweep took {took:?} to read"
        );
    }

    /// The 2026-12-12 bench run: an amplifier at full gain needs 30 to 120 uV at
    /// 9.5 kHz on every rung, under the NI 9263's 305 uV step. The review screen
    /// must say so; it said "No Warnings" and the run aborted at 9.1 kHz.
    #[test]
    fn rungs_under_one_output_step_are_a_warning() {
        use hertzforge_sine::service::{RungUnderStep, RungsUnderStep};
        let rung = |level_db: f64, drive_vpk: f64| RungUnderStep {
            level_db,
            drive_vpk,
            at_hz: 9500.93,
        };
        let under = RungsUnderStep {
            step_v: 305e-6,
            rungs: vec![rung(-12.0, 30.3e-6), rung(-6.0, 60.4e-6), rung(0.0, 120e-6)],
        };
        let c = drive_resolution(&under).expect("a warning");
        assert_eq!(c.code, "drive_resolution");
        assert_eq!(c.severity, Severity::Warning);
        assert!(c.message.contains("-12.0, -6.0, 0.0 dB"), "{}", c.message);
        assert!(
            c.message.contains("120 uV pk at 9500.9 Hz (at 0.0 dB)"),
            "{}",
            c.message
        );
        assert!(c.message.contains("(305 uV)"), "{}", c.message);
        assert_eq!(c.values["at_hz"], 9500.93);
        // Every rung over the step: nothing to say.
        let none = RungsUnderStep {
            step_v: 305e-6,
            rungs: Vec::new(),
        };
        assert!(drive_resolution(&none).is_none());
    }

    #[test]
    fn the_drive_headroom_is_the_largest_target_over_gain() {
        let mut p = SineProfile::new("flat");
        p.push(ProfileRow::accel(4.0, 1.0));
        p.push(ProfileRow::accel(33.0, 1.0));
        // 2 g/V at 4 Hz rising: the largest drive is 0.5 V pk at 4 Hz.
        let (f, g, t) = identified(|x| 2.0 * (x / 4.0).powi(2));
        let id = Identified {
            freqs: &f,
            gain: &g,
            trusted: &t,
        };
        let ok = drive_headroom(&p, (4.0, 33.0), &id, 1.0);
        assert_eq!(ok.severity, Severity::Info, "{}", ok.message);
        assert_eq!(ok.values["predicted"], 0.5);
        assert_eq!(ok.values["at_hz"], 4);
        let over = drive_headroom(&p, (4.0, 33.0), &id, 0.25);
        assert_eq!(over.severity, Severity::Warning);
        assert!(over.message.contains("(at 4.0 Hz)"), "{}", over.message);
    }
}
