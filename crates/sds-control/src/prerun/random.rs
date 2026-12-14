//! Random's pre-run checks (and Mixed Mode's floor, which is controlled the same
//! way): the control lines the trust gate will never correct, and the drive the
//! identification predicts at full level against the drive ceiling.

use super::{ranges_json, ranges_words, rnd, runs, words, Check, Severity};
use serde_json::json;

/// What the checks read: the control band's lines, the full-level reference on
/// them, and the identification on them.
#[derive(Debug, Clone, Copy)]
pub struct GainInputs<'a> {
    /// Each line's frequency, Hz.
    pub freqs: &'a [f64],
    /// The full-level reference on each line, in the control unit squared per Hz;
    /// a line whose reference is 0 is not controlled.
    pub reference: &'a [f64],
    /// The identified `|H|^2` on each line, control unit squared per volt squared.
    pub gain2: &'a [f64],
    /// The identification's coherence on each line.
    pub coherence: &'a [f64],
    /// The line spacing, Hz.
    pub df_hz: f64,
    /// The trust gate's gain floor, a fraction of the peak gain (0: off).
    pub trust_h_floor_frac: f64,
    /// The trust gate's coherence floor.
    pub trust_coherence: f64,
}

impl GainInputs<'_> {
    fn n(&self) -> usize {
        self.freqs
            .len()
            .min(self.reference.len())
            .min(self.gain2.len())
            .min(self.coherence.len())
    }

    /// The gain floor as `|H|^2`: `(frac * peak |H|)^2` over the band's lines, the
    /// controller's own rule; 0 when the floor is off.
    fn floor2(&self) -> f64 {
        if self.trust_h_floor_frac <= 0.0 {
            return 0.0;
        }
        let peak = self.gain2[..self.n()]
            .iter()
            .copied()
            .filter(|g| g.is_finite())
            .fold(0.0f64, f64::max);
        self.trust_h_floor_frac.powi(2) * peak
    }

    fn is_control(&self, k: usize) -> bool {
        self.reference[k] > 0.0
    }
}

fn has_gain(g2: f64) -> bool {
    g2.is_finite() && g2 > 0.0
}

/// `uncorrected_lines`: the control lines whose identified gain is under the
/// trust gate's gain floor. The controller seeds such a line as if its gain were
/// the floor and never corrects it, so it runs under the reference by the ratio
/// of its gain to the floor for the whole run; a line with no measured gain gets
/// no drive at all. A warning when there is any; the lines held for low coherence
/// only (which the loop may release at test level) are counted beside them.
pub fn uncorrected_lines(i: &GainInputs<'_>) -> Check {
    let n = i.n();
    let floor2 = i.floor2();
    let control: Vec<usize> = (0..n).filter(|&k| i.is_control(k)).collect();
    let total = control.len();
    let under: Vec<usize> = control
        .iter()
        .copied()
        .filter(|&k| floor2 > 0.0 && has_gain(i.gain2[k]) && i.gain2[k] < floor2)
        .collect();
    let no_gain: Vec<usize> = control
        .iter()
        .copied()
        .filter(|&k| !has_gain(i.gain2[k]))
        .collect();
    let coherence_held = control
        .iter()
        .filter(|&&k| {
            has_gain(i.gain2[k])
                && !(floor2 > 0.0 && i.gain2[k] < floor2)
                && i.coherence[k] < i.trust_coherence
        })
        .count();
    let mut never: Vec<usize> = under.iter().chain(&no_gain).copied().collect();
    never.sort_unstable();
    let ranges: Vec<(f64, f64)> = runs(&never)
        .into_iter()
        .map(|(a, b)| (i.freqs[a], i.freqs[b]))
        .collect();
    // Each held line's shortfall: its response is the reference times its gain
    // over the floor (a PSD ratio, so 10 log10).
    let shortfalls: Vec<f64> = under
        .iter()
        .map(|&k| 10.0 * (i.gain2[k] / floor2).log10())
        .collect();
    let worst = shortfalls.iter().copied().fold(f64::INFINITY, f64::min);
    let least = shortfalls.iter().copied().fold(f64::NEG_INFINITY, f64::max);
    let pct = 100.0 * i.trust_h_floor_frac;
    let values = json!({
        "control_lines": total,
        "lines": never.len(),
        "bands_hz": ranges_json(&ranges),
        "shortfall_db": if under.is_empty() { serde_json::Value::Null } else {
            json!({"least": rnd(least, 1), "worst": rnd(worst, 1)})
        },
        "no_gain_lines": no_gain.len(),
        "gain_floor_frac": rnd(i.trust_h_floor_frac, 4),
        "coherence_held_lines": coherence_held,
        "trust_coherence": rnd(i.trust_coherence, 3),
    });
    let later = if coherence_held > 0 {
        format!(
            " Of the {total} control lines, {coherence_held} start{} under the trust gate's \
             coherence floor of {}; the loop corrects {} once it measures {} coherent at test \
             level.",
            if coherence_held == 1 { "s" } else { "" },
            words(i.trust_coherence, 2),
            if coherence_held == 1 { "it" } else { "them" },
            if coherence_held == 1 { "it" } else { "them" }
        )
    } else {
        String::new()
    };
    if never.is_empty() {
        let why = if floor2 > 0.0 {
            format!(
                "every control line's gain is at or over {} % of the peak gain",
                words(pct, 1)
            )
        } else {
            "the trust gate has no gain floor, and every control line has a measured gain".into()
        };
        return Check::new(
            "uncorrected_lines",
            Severity::Info,
            format!("The control loop can correct all {total} control lines: {why}.{later}"),
            values,
        );
    }
    let mut parts: Vec<String> = Vec::new();
    if !under.is_empty() {
        let size = if (worst - least).abs() < 0.05 {
            format!("{} dB", words(-worst, 1))
        } else {
            format!("{} to {} dB", words(-least, 1), words(-worst, 1))
        };
        parts.push(format!(
            "{} of {total} control lines have a gain under {} % of the peak gain: the control \
             loop never corrects them, and they will run about {size} under the reference for \
             the whole run",
            under.len(),
            words(pct, 1),
        ));
    }
    if !no_gain.is_empty() {
        parts.push(format!(
            "{} control line{} no measured gain and will get no drive",
            no_gain.len(),
            if no_gain.len() == 1 { " has" } else { "s have" }
        ));
    }
    Check::new(
        "uncorrected_lines",
        Severity::Warning,
        format!(
            "{} ({}).{later}",
            capital(&parts.join("; ")),
            ranges_words(&ranges, 6)
        ),
        values,
    )
}

/// `drive_headroom`: the drive rms the identification predicts at full level (the
/// controller's own seed: the reference over the gain, the gain raised to the
/// trust gate's floor), against the drive ceiling. A warning when the prediction
/// is over the ceiling: the drive is held there and the response falls short.
pub fn drive_headroom(i: &GainInputs<'_>, drive_ceiling_vrms: f64) -> Check {
    let n = i.n();
    let floor2 = i.floor2();
    let ms: f64 = (0..n)
        .filter(|&k| i.is_control(k) && has_gain(i.gain2[k]))
        .map(|k| i.reference[k] / i.gain2[k].max(floor2) * i.df_hz)
        .sum();
    let predicted = ms.sqrt();
    headroom_check(predicted, drive_ceiling_vrms, "V rms")
}

/// The drive-headroom finding for a predicted drive and its ceiling, in `unit`. A
/// prediction of nothing means the identification is trusted on none of the
/// band's lines: a warning, since the first drive at full level is then a guess.
pub(crate) fn headroom_check(predicted: f64, ceiling: f64, unit: &str) -> Check {
    let headroom_db = 20.0 * (ceiling / predicted).log10();
    let values = json!({
        "predicted": rnd(predicted, 4),
        "ceiling": rnd(ceiling, 4),
        "unit": unit,
        "headroom_db": rnd(headroom_db, 1),
    });
    if !(predicted.is_finite() && predicted > 0.0) {
        return Check::new(
            "drive_headroom",
            Severity::Warning,
            format!(
                "The identification is not trusted anywhere in the test's band, so the drive at \
                 full level cannot be predicted against the drive ceiling of {} {unit}.",
                sig(ceiling)
            ),
            values,
        );
    }
    if predicted > ceiling {
        Check::new(
            "drive_headroom",
            Severity::Warning,
            format!(
                "The identification predicts a full-level drive of {} {unit}, over the drive \
                 ceiling of {} {unit}: the drive will be held at the ceiling, and the response \
                 will fall about {} dB short of the reference at full level.",
                sig(predicted),
                sig(ceiling),
                words(-headroom_db, 1)
            ),
            values,
        )
    } else {
        Check::new(
            "drive_headroom",
            Severity::Info,
            format!(
                "The identification predicts a full-level drive of {} {unit}, {} dB under the \
                 drive ceiling of {} {unit}.",
                sig(predicted),
                words(headroom_db, 1),
                sig(ceiling)
            ),
            values,
        )
    }
}

/// Three significant digits, for a sentence.
pub(crate) fn sig(x: f64) -> String {
    if !(x.is_finite()) || x == 0.0 {
        return format!("{x}");
    }
    let d = (2 - x.abs().log10().floor() as i32).max(0) as usize;
    format!("{x:.d$}")
}

/// The checks of a Random run whose identification is done: the service's
/// identification on the control band's lines (`lines`, the live display's), at
/// the run's trust gate and drive ceiling.
pub fn for_run(
    svc: &hertzforge_random::RandomService,
    lines: &crate::random::view::Lines,
    control: &crate::random::config::Control,
    df_hz: f64,
) -> Vec<Check> {
    let (lo, hi) = svc.loop_config().band_bins();
    let band = |v: &[f64]| -> Vec<f64> {
        if lo < hi && hi <= v.len() {
            v[lo..hi].to_vec()
        } else {
            Vec::new()
        }
    };
    let (gain2, coherence) = (band(svc.frf_mag2()), band(svc.coherence_curve()));
    let inputs = GainInputs {
        freqs: &lines.freqs,
        reference: &lines.reference,
        gain2: &gain2,
        coherence: &coherence,
        df_hz,
        trust_h_floor_frac: control.trust_h_floor_frac,
        trust_coherence: control.trust_coherence,
    };
    vec![
        uncorrected_lines(&inputs),
        drive_headroom(&inputs, control.drive_ceiling_vrms),
    ]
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

    /// A bare-armature shaker as a bench test met it: acceleration per volt rising as the
    /// square of frequency below its suspension, flat above, on 0.25 Hz lines from
    /// 5 to 500 Hz with a flat reference.
    fn stiffness_shaker() -> (Vec<f64>, Vec<f64>, Vec<f64>, Vec<f64>) {
        let df = 0.25;
        let freqs: Vec<f64> = (20..=2000).map(|k| k as f64 * df).collect();
        let fc = 40.0;
        let gain2: Vec<f64> = freqs
            .iter()
            .map(|&f| {
                let g = 22.0 * (f / fc).powi(2) / (1.0 + (f / fc).powi(2));
                g * g
            })
            .collect();
        let reference = vec![0.01; freqs.len()];
        let coherence = vec![0.99; freqs.len()];
        (freqs, reference, gain2, coherence)
    }

    fn inputs<'a>(
        f: &'a [f64],
        r: &'a [f64],
        g: &'a [f64],
        c: &'a [f64],
        frac: f64,
    ) -> GainInputs<'a> {
        GainInputs {
            freqs: f,
            reference: r,
            gain2: g,
            coherence: c,
            df_hz: 0.25,
            trust_h_floor_frac: frac,
            trust_coherence: 0.5,
        }
    }

    /// On the bench, with the gain floor at 0.05 of the peak, the bottom of a 5 to 500 Hz
    /// band on a stiffness-controlled shaker is never corrected. The check names
    /// the band and how far short it runs.
    #[test]
    fn the_bottom_of_the_band_under_the_gain_floor_is_named_with_its_shortfall() {
        let (f, r, g, c) = stiffness_shaker();
        let check = uncorrected_lines(&inputs(&f, &r, &g, &c, 0.05));
        assert_eq!(check.code, "uncorrected_lines");
        assert_eq!(check.severity, Severity::Warning, "{}", check.message);
        let v = &check.values;
        let band = &v["bands_hz"][0];
        assert_eq!(band[0], 5, "{v:?}");
        // |H| = 0.05 peak, the peak being 21.86 at 500 Hz, where
        // (f/40)^2 / (1 + (f/40)^2) = 0.0497: f = 9.15 Hz, the last line under it 9.0.
        let hi = band[1].as_f64().unwrap();
        assert!((9.0..=9.25).contains(&hi), "{v:?}");
        assert_eq!(v["bands_hz"].as_array().unwrap().len(), 1);
        let worst = v["shortfall_db"]["worst"].as_f64().unwrap();
        let least = v["shortfall_db"]["least"].as_f64().unwrap();
        // At 5 Hz the gain is 20 log10(0.0154 / 0.05) = -10.2 dB under the floor.
        assert!((-10.5..=-10.0).contains(&worst), "{worst}");
        assert!((-0.5..=0.0).contains(&least), "{least}");
        assert!(check.message.contains("5.0 to 9."), "{}", check.message);
        assert!(
            check.message.contains("never corrects"),
            "{}",
            check.message
        );
    }

    #[test]
    fn with_the_floor_off_every_line_is_correctable() {
        let (f, r, g, c) = stiffness_shaker();
        let check = uncorrected_lines(&inputs(&f, &r, &g, &c, 0.0));
        assert_eq!(check.severity, Severity::Info, "{}", check.message);
        assert_eq!(check.values["lines"], 0);
        assert_eq!(check.values["control_lines"], f.len());
    }

    #[test]
    fn lines_held_for_coherence_are_counted_but_not_warned() {
        let (f, r, g, mut c) = stiffness_shaker();
        for x in c.iter_mut().take(10) {
            *x = 0.2;
        }
        let check = uncorrected_lines(&inputs(&f, &r, &g, &c, 0.0));
        assert_eq!(check.severity, Severity::Info);
        assert_eq!(check.values["coherence_held_lines"], 10);
        assert!(
            check
                .message
                .contains("Of the 1981 control lines, 10 start under"),
            "{}",
            check.message
        );
        assert!(!check.message.contains("more line"), "{}", check.message);
    }

    #[test]
    fn a_line_with_no_gain_is_never_corrected() {
        let (f, r, mut g, c) = stiffness_shaker();
        g[100] = 0.0;
        let check = uncorrected_lines(&inputs(&f, &r, &g, &c, 0.0));
        assert_eq!(check.severity, Severity::Warning);
        assert_eq!(check.values["no_gain_lines"], 1);
        assert!(
            check.message.contains("no measured gain"),
            "{}",
            check.message
        );
    }

    #[test]
    fn a_line_with_no_reference_is_not_a_control_line() {
        let (f, mut r, g, c) = stiffness_shaker();
        // A 20 Hz profile: nothing under 20 Hz is controlled.
        for (x, &fr) in r.iter_mut().zip(&f) {
            if fr < 20.0 {
                *x = 0.0;
            }
        }
        let check = uncorrected_lines(&inputs(&f, &r, &g, &c, 0.05));
        assert_eq!(check.severity, Severity::Info, "{}", check.message);
    }

    #[test]
    fn the_drive_headroom_is_the_seed_against_the_ceiling() {
        // A flat gain of 10 g/V and 0.01 g^2/Hz over 100 lines of 1 Hz: the drive
        // is sqrt(100 * 0.01 / 100) = 0.1 V rms.
        let f: Vec<f64> = (1..=100).map(f64::from).collect();
        let r = vec![0.01; 100];
        let g = vec![100.0; 100];
        let c = vec![1.0; 100];
        let i = GainInputs {
            df_hz: 1.0,
            ..inputs(&f, &r, &g, &c, 0.0)
        };
        let ok = drive_headroom(&i, 1.0);
        assert_eq!(ok.severity, Severity::Info);
        assert_eq!(ok.values["predicted"], 0.1);
        assert_eq!(ok.values["headroom_db"], 20.0);
        let over = drive_headroom(&i, 0.05);
        assert_eq!(over.severity, Severity::Warning);
        assert_eq!(over.values["headroom_db"], -6.0);
        assert!(
            over.message.contains("over the drive ceiling"),
            "{}",
            over.message
        );
    }

    /// With no control line measured, nothing can be predicted: a warning that
    /// says the identification is trusted nowhere, not a quiet note.
    #[test]
    fn no_trusted_line_is_a_headroom_warning() {
        let (f, r, _, c) = stiffness_shaker();
        let g = vec![0.0; f.len()];
        let check = drive_headroom(&inputs(&f, &r, &g, &c, 0.05), 2.0);
        assert_eq!(check.severity, Severity::Warning, "{}", check.message);
        assert!(
            check
                .message
                .contains("not trusted anywhere in the test's band"),
            "{}",
            check.message
        );
        assert_eq!(check.values["predicted"], 0);
        assert!(check.values["headroom_db"].is_null(), "{:?}", check.values);
    }
}
