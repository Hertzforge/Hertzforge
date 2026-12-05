//! Mixed Mode's tone check: the sums and differences of the tones that land on the
//! floor's controlled lines.
//!
//! The controller leaves a span about each tone that stands still out of the
//! floor's average, but not the tones' sums and differences. A shaker, an
//! amplifier or the article that is not quite linear puts energy there, the floor
//! law sees it as floor it did not drive and cannot take it out, and the line runs
//! high (on a bench run, 43.04 = 19.44 + 23.6 Hz ran 12.8 dB high and the floor law gave up).

use super::{rnd, words, Check, Severity};
use serde_json::{json, Value};

/// The products the finding names in words, at most.
const NAMED: usize = 6;

/// One tone as the check reads it.
#[derive(Debug, Clone, PartialEq)]
pub struct Tone {
    /// The lowest and highest frequency its motion reaches, Hz; equal for a tone
    /// that stands still.
    pub freq_hz: (f64, f64),
    /// Its peak amplitude at full level, control unit (the largest over its
    /// motion).
    pub peak: f64,
    /// When it plays on the test clock, seconds: on, and off (infinite when it
    /// plays to the end).
    pub window_s: (f64, f64),
}

impl Tone {
    /// A tone that plays for the whole test.
    pub fn new(freq_hz: (f64, f64), peak: f64) -> Tone {
        Tone {
            freq_hz,
            peak,
            window_s: (0.0, f64::INFINITY),
        }
    }

    fn plays_with(&self, other: &Tone) -> bool {
        self.window_s.0 < other.window_s.1 && other.window_s.0 < self.window_s.1
    }

    fn fixed(&self) -> Option<f64> {
        let (a, b) = self.freq_hz;
        ((b - a).abs() <= 1e-9 * a.abs().max(1.0)).then_some(a)
    }
}

/// `tone_products`: every sum and difference of two tones that stand still that
/// lands inside the floor's band and outside every span left out of its average.
/// For each, how far the weaker of the two tones stands over the floor's reference
/// on that line (rms against rms): a distortion product that many dB under the
/// tone already equals the floor there. A warning when there is any. Pairs where
/// either tone sweeps are counted, not checked: their products move. Two tones
/// that never play at the same time make no product.
pub fn tone_products(
    tones: &[Tone],
    band_hz: (f64, f64),
    excluded: &[(f64, f64)],
    df_hz: f64,
    floor_psd: &dyn Fn(f64) -> Option<f64>,
) -> Check {
    let mut rows: Vec<(f64, f64, f64, &'static str, f64)> = Vec::new();
    let mut moving_pairs = 0usize;
    for i in 0..tones.len() {
        for j in i + 1..tones.len() {
            if !tones[i].plays_with(&tones[j]) {
                continue;
            }
            let (Some(a), Some(b)) = (tones[i].fixed(), tones[j].fixed()) else {
                moving_pairs += 1;
                continue;
            };
            let (lo, hi) = if a <= b { (a, b) } else { (b, a) };
            let weaker = tones[i].peak.min(tones[j].peak);
            for (f, op) in [(lo + hi, "+"), (hi - lo, "-")] {
                if f < band_hz.0 || f > band_hz.1 {
                    continue;
                }
                if excluded.iter().any(|&(x, y)| f >= x && f <= y) {
                    continue;
                }
                let Some(psd) = floor_psd(f).filter(|p| *p > 0.0) else {
                    continue;
                };
                let line_rms = (psd * df_hz).sqrt();
                let over_db = 20.0 * ((weaker / std::f64::consts::SQRT_2) / line_rms).log10();
                rows.push((f, hi, lo, op, over_db));
            }
        }
    }
    rows.sort_by(|x, y| x.0.total_cmp(&y.0));
    let values = json!({
        "products": rows.iter().map(|&(f, hi, lo, op, over)| json!({
            "hz": rnd(f, 2),
            "of_hz": [rnd(if op == "+" { lo } else { hi }, 2), rnd(if op == "+" { hi } else { lo }, 2)],
            "kind": if op == "+" { "sum" } else { "difference" },
            "tone_over_floor_db": rnd(over, 1),
        })).collect::<Vec<Value>>(),
        "moving_pairs": moving_pairs,
        "line_spacing_hz": rnd(df_hz, 4),
    });
    let moving = if moving_pairs > 0 {
        format!(
            " {moving_pairs} pair{} with a tone that sweeps {} not checked: {} products move.",
            if moving_pairs == 1 { "" } else { "s" },
            if moving_pairs == 1 { "is" } else { "are" },
            if moving_pairs == 1 { "its" } else { "their" },
        )
    } else {
        String::new()
    };
    if rows.is_empty() {
        return Check::new(
            "tone_products",
            Severity::Info,
            format!(
                "No sum or difference of two tones that stand still lands on the floor's \
                 controlled lines.{moving}"
            ),
            values,
        );
    }
    let named: Vec<String> = rows
        .iter()
        .take(NAMED)
        .map(|&(f, hi, lo, op, _)| {
            let pair = if op == "+" {
                format!("{} + {}", words(lo, 2), words(hi, 2))
            } else {
                format!("{} - {}", words(hi, 2), words(lo, 2))
            };
            format!("{} Hz ({pair} Hz)", words(f, 2))
        })
        .collect();
    let more = rows.len().saturating_sub(NAMED);
    let list = if more > 0 {
        format!("{} and {more} more", named.join(", "))
    } else {
        named.join(", ")
    };
    let (f_most, _, _, _, most) = rows
        .iter()
        .copied()
        .max_by(|x, y| x.4.total_cmp(&y.4))
        .expect("rows is not empty");
    Check::new(
        "tone_products",
        Severity::Warning,
        format!(
            "{} sum{} or difference{} of the tones land{} on the floor's controlled lines, where \
             the floor law cannot take out what distortion puts there: {list}. At {} Hz a \
             distortion product {} dB under the weaker tone would already equal the floor's \
             reference.{moving}",
            rows.len(),
            if rows.len() == 1 { "" } else { "s" },
            if rows.len() == 1 { "" } else { "s" },
            if rows.len() == 1 { "s" } else { "" },
            words(f_most, 2),
            words(most, 1),
        ),
        values,
    )
}

/// The checks of a Mixed Mode run whose identification is done, from its
/// configuration: the core's (`core`) for the tones, the floor and when each part
/// plays, and the derived facts configure returned (`derived`) for the floor's
/// band, the realized line spacing and the spans left out of the floor's average.
pub fn for_run(core: &hertzforge_mixed::MixedConfig, derived: &Value) -> Vec<Check> {
    use hertzforge_mixed::PartBody;
    let motions = core.motions().unwrap_or_default();
    let tones: Vec<Tone> = core
        .parts
        .iter()
        .zip(motions.iter())
        .filter(|(p, _)| p.enabled)
        .filter_map(|(p, m)| {
            let (PartBody::Tone(t), Some(m)) = (&p.body, m) else {
                return None;
            };
            let peak = [m.lo_hz, m.hi_hz]
                .iter()
                .filter_map(|&f| t.amplitude.g_pk_at(f))
                .fold(0.0f64, f64::max);
            Some(Tone {
                freq_hz: (m.lo_hz, m.hi_hz),
                peak,
                window_s: (p.window.on_s, p.window.off_s.unwrap_or(f64::INFINITY)),
            })
        })
        .collect();
    let pair = |v: &Value| Some((v[0].as_f64()?, v[1].as_f64()?));
    let band_hz = pair(&derived["band_hz"])
        .or_else(|| core.floor().and_then(|f| f.band()))
        .unwrap_or((0.0, 0.0));
    let df_hz = derived["grid"]["df_hz"]
        .as_f64()
        .filter(|d| *d > 0.0)
        .unwrap_or(core.df_hz);
    let excluded: Vec<(f64, f64)> = derived["exclusion"]
        .as_array()
        .map(|a| {
            a.iter()
                .filter_map(|e| Some((e["lo_hz"].as_f64()?, e["hi_hz"].as_f64()?)))
                .collect()
        })
        .unwrap_or_default();
    let lines = core
        .floor()
        .and_then(|f| f.breakpoints.interpolate(df_hz, band_hz.1).ok());
    let floor_psd = |f: f64| -> Option<f64> {
        let l = lines.as_ref()?;
        let k = ((f - l.f0_hz) / l.df_hz).round();
        (k >= 0.0).then(|| l.psd.get(k as usize).copied()).flatten()
    };
    if tones.len() < 2 {
        return vec![Check::new(
            "tone_products",
            Severity::Info,
            "The test has fewer than two tones, so no sum or difference of tones lands on the \
             floor."
                .to_owned(),
            json!({"products": [], "moving_pairs": 0, "line_spacing_hz": rnd(df_hz, 4)}),
        )];
    }
    vec![tone_products(&tones, band_hz, &excluded, df_hz, &floor_psd)]
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A bench run's floor: 15 to 500 Hz, 0.0015 g^2/Hz at 15 rising to 0.01 at 100, flat
    /// to 300, 0.001 at 500, joined on log-log axes.
    fn floor(f: f64) -> Option<f64> {
        let pts = [(15.0, 0.0015), (100.0, 0.01), (300.0, 0.01), (500.0, 0.001)];
        pts.windows(2).find_map(|w| {
            let ((f0, p0), (f1, p1)): ((f64, f64), (f64, f64)) = (w[0], w[1]);
            (f >= f0 && f <= f1).then(|| {
                let t = (f / f0).ln() / (f1 / f0).ln();
                (p0.ln() * (1.0 - t) + p1.ln() * t).exp()
            })
        })
    }

    /// The bench run's seven fixed tones (Hz, g peak).
    fn tones(scale: f64) -> Vec<Tone> {
        [
            (19.44, 1.944),
            (23.6, 2.36),
            (38.88, 2.5),
            (58.32, 1.5),
            (94.4, 1.5),
            (188.8, 1.5),
            (283.2, 1.5),
        ]
        .iter()
        .map(|&(f, a)| Tone::new((f, f), a * scale))
        .collect()
    }

    fn exclusions(t: &[Tone]) -> Vec<(f64, f64)> {
        t.iter()
            .map(|t| (t.freq_hz.0 - 2.0, t.freq_hz.0 + 2.0))
            .collect()
    }

    /// On the bench, the floor lines at 43.04, 62.48 and 81.92 Hz ran 6 to 13 dB high and
    /// the floor law aborted. Each is a sum of two of the tones; the check names
    /// all three.
    #[test]
    fn the_tone_sums_that_tripped_the_floor_are_named() {
        let t = tones(1.0);
        let c = tone_products(&t, (15.0, 500.0), &exclusions(&t), 1.0, &floor);
        assert_eq!(c.code, "tone_products");
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        let hz: Vec<f64> = c.values["products"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| p["hz"].as_f64().unwrap())
            .collect();
        for f in [43.04, 62.48, 81.92] {
            assert!(hz.contains(&f), "{f} not in {hz:?}");
        }
        let first = &c.values["products"][0];
        assert!(
            c.message.contains("43.04 Hz (19.44 + 23.60 Hz)"),
            "{}",
            c.message
        );
        // 38.88 - 19.44 = 19.44 lands on a tone's own span: left out.
        assert!(!hz.contains(&19.44), "{hz:?}");
        assert!(first["tone_over_floor_db"].as_f64().unwrap() > 0.0);
    }

    /// A second bench run halved the tones and the run held: the same lines, 6 dB less
    /// exposed.
    #[test]
    fn halving_the_tones_lowers_the_exposure_by_six_db() {
        let full = tones(1.0);
        let half = tones(0.5);
        let a = tone_products(&full, (15.0, 500.0), &exclusions(&full), 1.0, &floor);
        let b = tone_products(&half, (15.0, 500.0), &exclusions(&half), 1.0, &floor);
        let x = a.values["products"][0]["tone_over_floor_db"]
            .as_f64()
            .unwrap();
        let y = b.values["products"][0]["tone_over_floor_db"]
            .as_f64()
            .unwrap();
        assert!((x - y - 6.0).abs() < 0.11, "{x} {y}");
    }

    #[test]
    fn products_outside_the_band_or_on_a_left_out_span_are_not_named() {
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((300.0, 300.0), 1.0),
        ];
        // 400 Hz is out of a 50 to 350 Hz band; 200 Hz is left out.
        let c = tone_products(&t, (50.0, 350.0), &[(198.0, 202.0)], 1.0, &|_| Some(0.01));
        assert_eq!(c.severity, Severity::Info, "{}", c.message);
    }

    #[test]
    fn tones_that_never_play_together_make_no_product() {
        let mut t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((130.0, 130.0), 1.0),
        ];
        let together = tone_products(&t, (20.0, 2000.0), &[], 1.0, &|_| Some(0.01));
        assert_eq!(together.severity, Severity::Warning, "{}", together.message);
        t[0].window_s = (0.0, 10.0);
        t[1].window_s = (10.0, f64::INFINITY);
        let apart = tone_products(&t, (20.0, 2000.0), &[], 1.0, &|_| Some(0.01));
        assert_eq!(apart.severity, Severity::Info, "{}", apart.message);
    }

    #[test]
    fn a_sweeping_tone_is_counted_not_checked() {
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((200.0, 400.0), 1.0),
        ];
        let c = tone_products(&t, (20.0, 2000.0), &[], 1.0, &|_| Some(0.01));
        assert_eq!(c.severity, Severity::Info);
        assert_eq!(c.values["moving_pairs"], 1);
        assert!(c.message.contains("not checked"), "{}", c.message);
    }
}
