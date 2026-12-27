//! The pulse modules' pre-run checks: how much of a classical pulse's energy the
//! identification covers, and which of an SRS's bands it covers.

use super::random::sig;
use super::{ranges_json, ranges_words, rnd, runs, words, Check, Severity};
use serde_json::{json, Value};

/// The share of a classical pulse's energy outside the lines the controller
/// trusts at which the check warns, even when the run is not held for it: the
/// classical law's drive is zero on those lines (its seed and every correction
/// touch only the trusted ones), so the pulse is missing that energy.
pub const UNCOVERED_WARN: f64 = 0.05;

/// `drive_headroom` for the pulse modules: the drive's peak the identification says the
/// pulse needs at `level_db`, against the ceiling a drive is held at and the abort that
/// stops the run before its first pulse.
pub fn pulse_headroom(vpk: f64, level_db: f64, ceiling: f64, abort: f64) -> Check {
    let at = if level_db.abs() < 0.05 {
        "at full level".to_owned()
    } else {
        format!("at {} dB", words(level_db, 1))
    };
    // a limit as it was typed: 10, not 10.0
    let typed = |v: f64| format!("{}", (v * 1000.0).round() / 1000.0);
    let short_db = |limit: f64| words(20.0 * (vpk / limit).log10(), 1);
    let (severity, message) = if !(vpk.is_finite() && vpk > 0.0) {
        (
            Severity::Warning,
            format!(
                "The drive this test needs {at} cannot be predicted from the identification; \
                 it is not checked against the drive ceiling of {} V.",
                typed(ceiling)
            ),
        )
    } else if vpk > abort {
        (
            Severity::Warning,
            format!(
                "The identification predicts a drive of {} V pk {at}, over the drive abort of \
                 {} V: the run will stop before its first pulse. Lower the test by {} dB or \
                 more to come under the ceiling of {} V.",
                sig(vpk),
                typed(abort),
                short_db(ceiling),
                typed(ceiling)
            ),
        )
    } else if vpk > ceiling {
        (
            Severity::Warning,
            format!(
                "The identification predicts a drive of {} V pk {at}, over the drive ceiling \
                 of {} V: the drive will be held at the ceiling, and the pulse will fall about \
                 {} dB short.",
                sig(vpk),
                typed(ceiling),
                short_db(ceiling)
            ),
        )
    } else {
        (
            Severity::Info,
            format!(
                "The identification predicts a drive of {} V pk {at}, {} dB under the drive \
                 ceiling of {} V.",
                sig(vpk),
                words(20.0 * (ceiling / vpk).log10(), 1),
                typed(ceiling)
            ),
        )
    };
    Check::new(
        "drive_headroom",
        severity,
        message,
        json!({
            "predicted": rnd(vpk, 4),
            "ceiling": rnd(ceiling, 4),
            "unit": "V pk",
            "headroom_db": rnd(20.0 * (ceiling / vpk).log10(), 1),
            "level_db": rnd(level_db, 2),
            "abort": rnd(abort, 4),
        }),
    )
}

/// The uncovered lines the finding names, at most.
const NAMED_LINES: usize = 6;

/// The identification on its own lines: its spacing and coherence.
#[derive(Debug, Clone, Copy)]
pub struct IdentLines<'a> {
    pub df_hz: f64,
    pub coherence: &'a [f64],
    /// The band it excited, Hz.
    pub band_hz: (f64, f64),
}

impl IdentLines<'_> {
    fn coherence_at(&self, f: f64) -> Option<f64> {
        if self.df_hz.is_nan() || self.df_hz <= 0.0 {
            return None;
        }
        let k = (f / self.df_hz).round() as usize;
        self.coherence.get(k).copied()
    }
}

/// `pulse_coverage`: the full-level reference's energy on the pulse grid's lines,
/// against the lines the controller trusts (the identification's coherence and the
/// reference's own floor). The other lines are not driven at all. A
/// warning when the trusted lines cover less than the setup's `min_band_energy`
/// (the run holds before any pulse) or when the uncovered share is
/// [`UNCOVERED_WARN`] or more; the finding names the lines that hold the most of
/// it, with their coherence (or, when it is spread too thinly for any line to
/// stand out, the span it lies over), and how much lies outside the
/// identification's band.
pub fn pulse_coverage(
    reference: &[f64],
    fs_hz: f64,
    trusted: &[bool],
    ident: &IdentLines<'_>,
    min_band_energy: f64,
) -> Check {
    let n = reference.len();
    if n < 2 || !n.is_power_of_two() || fs_hz.is_nan() || fs_hz <= 0.0 {
        return Check::new(
            "pulse_coverage",
            Severity::Info,
            "The pulse's energy could not be read on the identification's lines.".into(),
            json!({}),
        );
    }
    let spectrum = hertzforge_twr::grid::rfft_half(reference, n);
    let energy: Vec<f64> = spectrum.iter().map(|&(re, im)| re * re + im * im).collect();
    let total: f64 = energy.iter().sum();
    let df = fs_hz / n as f64;
    let coverage = hertzforge_twr::law::mask_energy_coverage(&spectrum, trusted);
    let share = |k: usize| if total > 0.0 { energy[k] / total } else { 0.0 };
    let mut uncovered: Vec<usize> = (0..energy.len())
        .filter(|&k| !trusted.get(k).copied().unwrap_or(false) && share(k) >= 0.001)
        .collect();
    uncovered.sort_by(|&a, &b| share(b).total_cmp(&share(a)).then(a.cmp(&b)));
    let named: Vec<usize> = uncovered.iter().take(NAMED_LINES).copied().collect();
    let (lo, hi) = ident.band_hz;
    let below: f64 = (0..energy.len())
        .filter(|&k| (k as f64) * df < lo)
        .map(share)
        .sum();
    let above: f64 = (0..energy.len())
        .filter(|&k| (k as f64) * df > hi)
        .map(share)
        .sum();
    let values = json!({
        "coverage": rnd(coverage, 3),
        "min_band_energy": rnd(min_band_energy, 3),
        "uncovered": named.iter().map(|&k| json!({
            "hz": rnd(k as f64 * df, 2),
            "share": rnd(share(k), 3),
            "coherence": ident.coherence_at(k as f64 * df).map_or(Value::Null, |c| rnd(c, 2)),
        })).collect::<Vec<_>>(),
        "below_band_share": rnd(below, 3),
        "above_band_share": rnd(above, 3),
        "identification_band_hz": [rnd(lo, 2), rnd(hi, 2)],
        "line_spacing_hz": rnd(df, 4),
        "identification_spacing_hz": rnd(ident.df_hz, 4),
    });
    let pct = |x: f64| words(100.0 * x, 1);
    let lines = named
        .iter()
        .map(|&k| {
            let c = ident
                .coherence_at(k as f64 * df)
                .map_or(String::new(), |c| format!(", coherence {}", words(c, 2)));
            format!("{} Hz ({} %{c})", words(k as f64 * df, 1), pct(share(k)))
        })
        .collect::<Vec<_>>()
        .join(", ");
    // Where the uncovered energy is: its largest lines, or the span of the lines
    // that carry any of it when none stands out; nothing when there is none.
    let carrying: Vec<f64> = (0..energy.len())
        .filter(|&k| !trusted.get(k).copied().unwrap_or(false) && share(k) > 0.0)
        .map(|k| k as f64 * df)
        .collect();
    let (most, spread) = if !named.is_empty() {
        (
            format!(" The most uncovered energy is at {lines}."),
            format!(", most at {lines}"),
        )
    } else if let (Some(a), Some(b)) = (carrying.first(), carrying.last()) {
        let span = format!("spread thinly over {} to {} Hz", words(*a, 1), words(*b, 1));
        (
            format!(" The uncovered energy is {span}."),
            format!(", {span}"),
        )
    } else {
        (String::new(), String::new())
    };
    let outside = if below >= 0.01 || above >= 0.01 {
        let mut parts = Vec::new();
        if below >= 0.01 {
            parts.push(format!(
                "{} % lies below the identification's band",
                pct(below)
            ));
        }
        if above >= 0.01 {
            parts.push(format!("{} % above it", pct(above)));
        }
        format!(" Of the pulse's energy, {}.", parts.join(" and "))
    } else {
        String::new()
    };
    if coverage < min_band_energy {
        // What to change: the coherence comes up with a stronger or longer
        // identification, and a longer block resolves the low lines better (on
        // the bench, 2026-12-13, 2048 to 8192 points took 25 Hz from coherence
        // 0.63 to 0.85). The pulse's grid is always finer than the block, so no
        // block matches its lines.
        let remedy = format!(
            " Raise the identification drive, lengthen it, or choose a longer block (now {} \
             points, lines {} Hz apart) so the low lines are resolved better.",
            (fs_hz / ident.df_hz).round() as u64,
            words(ident.df_hz, 2)
        );
        return Check::new(
            "pulse_coverage",
            Severity::Warning,
            format!(
                "The lines the identification can be trusted on cover {} % of the pulse's energy, \
                 under the {} % the setup asks for, so the run holds before any pulse.{most}\
                 {outside}{remedy}",
                pct(coverage),
                pct(min_band_energy)
            ),
            values,
        );
    }
    if 1.0 - coverage >= UNCOVERED_WARN {
        return Check::new(
            "pulse_coverage",
            Severity::Warning,
            format!(
                "The lines the identification can be trusted on cover {} % of the pulse's energy: \
                 the other {} % lies on lines the controller does not drive at all, so the pulse \
                 is missing it for the whole run{spread}.{outside}",
                pct(coverage),
                pct(1.0 - coverage)
            ),
            values,
        );
    }
    Check::new(
        "pulse_coverage",
        Severity::Info,
        format!(
            "The lines the identification can be trusted on cover {} % of the pulse's energy.{outside}",
            pct(coverage)
        ),
        values,
    )
}

/// The identification as an SRS run draws it: its lines inside its band, `|H|`
/// and coherence on them.
#[derive(Debug, Clone, Copy)]
pub struct SrsIdent<'a> {
    pub freqs: &'a [f64],
    pub coherence: &'a [f64],
}

impl SrsIdent<'_> {
    /// The coherence at `f`, linear between the lines either side; `None` outside
    /// the lines.
    fn coherence_at(&self, f: f64) -> Option<f64> {
        let n = self.freqs.len().min(self.coherence.len());
        if n == 0 {
            return None;
        }
        let p = self.freqs[..n].partition_point(|&x| x < f);
        if p < n && (self.freqs[p] - f).abs() <= 1e-9 * f.max(1.0) {
            return Some(self.coherence[p]);
        }
        if p == 0 || p >= n {
            return None;
        }
        let (fa, fb) = (self.freqs[p - 1], self.freqs[p]);
        let t = (f - fa) / (fb - fa);
        Some(self.coherence[p - 1] * (1.0 - t) + self.coherence[p] * t)
    }
}

/// `band_coverage`: the SRS's band centres against the identification. A band
/// whose centre lies outside the identification's lines, or where its coherence
/// is under `min_coherence`, starts from a gain
/// the identification did not measure: the first pulse's drive there is a guess,
/// and that band can start far off its target. A warning when any band is so.
/// The service has no trust value of its own line by line, so `min_coherence` is
/// the value the identification's mean coherence must reach for the run to go on,
/// read here band by band.
pub fn band_coverage(centres: &[f64], ident: &SrsIdent<'_>, min_coherence: f64) -> Check {
    let mut rows: Vec<Value> = Vec::new();
    let mut idx: Vec<usize> = Vec::new();
    let mut outside = 0usize;
    for (i, &f) in centres.iter().enumerate() {
        match ident.coherence_at(f) {
            None => {
                outside += 1;
                idx.push(i);
                rows.push(json!({"hz": rnd(f, 2), "coherence": null, "why": "outside"}));
            }
            Some(c) if c < min_coherence => {
                idx.push(i);
                rows.push(json!({"hz": rnd(f, 2), "coherence": rnd(c, 2), "why": "coherence"}));
            }
            Some(_) => {}
        }
    }
    let ranges: Vec<(f64, f64)> = runs(&idx)
        .into_iter()
        .map(|(a, b)| (centres[a], centres[b]))
        .collect();
    let values = json!({
        "bands": centres.len(),
        "uncovered_bands": idx.len(),
        "bands_hz": ranges_json(&ranges),
        "uncovered": rows,
        "mean_coherence_hold": rnd(min_coherence, 3),
    });
    if idx.is_empty() {
        return Check::new(
            "band_coverage",
            Severity::Info,
            format!(
                "The identification covers all {} SRS bands with coherence at or over {}, the \
                 value its mean coherence must reach for the run to go on.",
                centres.len(),
                words(min_coherence, 2)
            ),
            values,
        );
    }
    let why = match (outside, idx.len() - outside) {
        (0, _) => format!(
            "where the identification's coherence is under {}, the value its mean coherence \
             must reach for the run to go on",
            words(min_coherence, 2)
        ),
        (_, 0) => "outside the identification's lines".to_owned(),
        _ => format!(
            "outside the identification's lines or where its coherence is under {}, the value \
             its mean coherence must reach for the run to go on",
            words(min_coherence, 2)
        ),
    };
    Check::new(
        "band_coverage",
        Severity::Warning,
        format!(
            "{} of {} SRS bands ({}) lie {why}: the first pulse's drive there rests on a gain \
             the identification did not measure, and those bands can start far off the target.",
            idx.len(),
            centres.len(),
            ranges_words(&ranges, 4)
        ),
        values,
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A bench run's grid: 51,200 Hz and 4096-sample records, 12.5 Hz lines.
    const FS: f64 = 51_200.0;
    const N: usize = 4096;

    /// A 20 g, 11 ms terminal peak sawtooth with rectangular compensation either
    /// side, zero net velocity and displacement, centred on the grid.
    fn sawtooth_reference() -> Vec<f64> {
        let m = (0.011 * FS).round() as usize;
        let pulse: Vec<f64> = (0..m).map(|i| 20.0 * i as f64 / (m - 1) as f64).collect();
        let comp = hertzforge_shock_common::naive_double_sided_compensation(&pulse, 2.0, 2.0, 1.0)
            .expect("compensated");
        let mut r = vec![0.0; N];
        let start = (N - comp.len()) / 2;
        r[start..start + comp.len()].copy_from_slice(&comp);
        r
    }

    /// On the bench, the identification's coherence was under the trust floor at 12.5,
    /// 25 and 37.5 Hz, where most of a compensated 11 ms pulse's energy lies on
    /// 12.5 Hz lines. The check names the coverage, says the run holds, and names
    /// the uncovered lines with their coherence.
    #[test]
    fn a_pulse_whose_energy_is_under_the_trusted_lines_is_named() {
        let r = sawtooth_reference();
        let df = FS / N as f64;
        let bins = N / 2 + 1;
        // Trusted from 50 Hz up, as on the bench: 0.10, 0.80 and 0.86 at the three
        // lowest lines against a 0.9 floor.
        let trusted: Vec<bool> = (0..bins).map(|k| k as f64 * df >= 50.0).collect();
        let mut coherence = vec![0.99; bins];
        coherence[1] = 0.10;
        coherence[2] = 0.80;
        coherence[3] = 0.86;
        let ident = IdentLines {
            df_hz: df,
            coherence: &coherence,
            band_hz: (10.0, 5000.0),
        };
        let c = pulse_coverage(&r, FS, &trusted, &ident, 0.9);
        assert_eq!(c.code, "pulse_coverage");
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        let coverage = c.values["coverage"].as_f64().unwrap();
        assert!(coverage < 0.9, "{coverage}");
        assert!(
            c.message.contains("holds before any pulse"),
            "{}",
            c.message
        );
        let first = &c.values["uncovered"][0];
        let hz = first["hz"].as_f64().unwrap();
        assert!([12.5, 25.0, 37.5].contains(&hz), "{first:?}");
        assert!(first["coherence"].as_f64().unwrap() < 0.9, "{first:?}");
        // What the check reports agrees with the controller's own sum.
        let spec = hertzforge_twr::grid::rfft_half(&r, N);
        let core = hertzforge_twr::law::mask_energy_coverage(&spec, &trusted);
        assert!((coverage - core).abs() < 6e-4, "{coverage} {core}");
    }

    /// An impulse spreads its energy evenly over every line, so no uncovered line
    /// holds enough to name: the finding gives the span instead, and still reads
    /// as a sentence.
    #[test]
    fn energy_spread_too_thinly_to_name_a_line_is_given_as_a_span() {
        let mut r = vec![0.0; N];
        r[N / 2] = 1.0;
        let df = FS / N as f64;
        let bins = N / 2 + 1;
        let trusted: Vec<bool> = (0..bins).map(|k| k as f64 * df < 10_000.0).collect();
        let coherence = vec![0.99; bins];
        let ident = IdentLines {
            df_hz: df,
            coherence: &coherence,
            band_hz: (0.0, 25_600.0),
        };
        let c = pulse_coverage(&r, FS, &trusted, &ident, 0.9);
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        assert_eq!(c.values["uncovered"].as_array().unwrap().len(), 0);
        assert!(
            c.message
                .contains("The uncovered energy is spread thinly over 10000.0 to 25600.0 Hz."),
            "{}",
            c.message
        );
        assert!(!c.message.contains("at ."), "{}", c.message);
        let r2 = pulse_coverage(&r, FS, &trusted, &ident, 0.3);
        assert!(
            r2.message.contains("for the whole run, spread thinly over"),
            "{}",
            r2.message
        );
    }

    #[test]
    fn a_covered_pulse_is_information() {
        let r = sawtooth_reference();
        let bins = N / 2 + 1;
        let trusted = vec![true; bins];
        let coherence = vec![0.99; bins];
        let ident = IdentLines {
            df_hz: FS / N as f64,
            coherence: &coherence,
            band_hz: (0.0, 20_000.0),
        };
        let c = pulse_coverage(&r, FS, &trusted, &ident, 0.9);
        assert_eq!(c.severity, Severity::Info, "{}", c.message);
        assert_eq!(c.values["coverage"], 1);
    }

    #[test]
    fn uncovered_energy_over_the_warning_share_warns_even_when_the_run_goes_on() {
        let r = sawtooth_reference();
        let df = FS / N as f64;
        let bins = N / 2 + 1;
        // Leave out only the line holding the most energy.
        let spec = hertzforge_twr::grid::rfft_half(&r, N);
        let e: Vec<f64> = spec.iter().map(|&(a, b)| a * a + b * b).collect();
        let top = (0..bins).max_by(|&a, &b| e[a].total_cmp(&e[b])).unwrap();
        let trusted: Vec<bool> = (0..bins).map(|k| k != top).collect();
        let coherence = vec![0.99; bins];
        let ident = IdentLines {
            df_hz: df,
            coherence: &coherence,
            band_hz: (0.0, 20_000.0),
        };
        let share = e[top] / e.iter().sum::<f64>();
        assert!(share >= UNCOVERED_WARN, "{share}");
        let c = pulse_coverage(&r, FS, &trusted, &ident, 1.0 - share - 0.01);
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        assert!(c.message.contains("does not drive at all"), "{}", c.message);
    }

    /// SRS bands at 12 an octave from 20 Hz on an identification of 6.25 Hz lines
    /// (25,600 Hz, a 4096 block) whose coherence is low under 30 Hz, as an
    /// AC-coupled amplifier leaves it: the bottom bands are named.
    #[test]
    fn srs_bands_where_the_identification_is_not_coherent_are_named() {
        let centres: Vec<f64> = (0..=96)
            .map(|k| 20.0 * (k as f64 / 12.0).exp2())
            .filter(|&f| f <= 2000.0)
            .collect();
        let freqs: Vec<f64> = (1..=400).map(|k| k as f64 * 6.25).collect();
        let coherence: Vec<f64> = freqs
            .iter()
            .map(|&f| if f < 30.0 { 0.3 } else { 0.99 })
            .collect();
        let ident = SrsIdent {
            freqs: &freqs,
            coherence: &coherence,
        };
        let c = band_coverage(&centres, &ident, 0.8);
        assert_eq!(c.code, "band_coverage");
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        assert_eq!(c.values["bands_hz"][0][0], 20);
        let hi = c.values["bands_hz"][0][1].as_f64().unwrap();
        assert!(hi < 31.25 && hi > 28.0, "{hi}");
        assert!(c.message.contains("20.0 to"), "{}", c.message);
        // The value is the identification's mean-coherence hold, and says so.
        assert_eq!(c.values["mean_coherence_hold"], 0.8);
        assert!(
            c.message
                .contains("under 0.80, the value its mean coherence must reach"),
            "{}",
            c.message
        );
        // Every band covered: information.
        let ok = band_coverage(&centres[12..], &ident, 0.8);
        assert_eq!(ok.severity, Severity::Info, "{}", ok.message);
        assert!(
            ok.message.contains("mean coherence must reach"),
            "{}",
            ok.message
        );
    }

    #[test]
    fn srs_bands_outside_the_identification_are_named() {
        let centres = [5.0, 100.0, 9000.0];
        let freqs: Vec<f64> = (1..=100).map(|k| k as f64 * 10.0).collect();
        let coherence = vec![0.99; 100];
        let ident = SrsIdent {
            freqs: &freqs,
            coherence: &coherence,
        };
        let c = band_coverage(&centres, &ident, 0.8);
        assert_eq!(c.values["uncovered_bands"], 2);
        assert_eq!(c.values["uncovered"][0]["why"], "outside");
        assert!(
            c.message.contains("outside the identification's lines"),
            "{}",
            c.message
        );
    }
}
