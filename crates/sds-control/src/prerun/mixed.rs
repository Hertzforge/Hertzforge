//! Mixed Mode's tone check: the distortion products of the tones that land on the
//! floor's controlled lines.
//!
//! The controller leaves a span about each tone that stands still out of the
//! floor's average, but not the tones' harmonics, sums, differences or
//! third-order products. A shaker, an amplifier or an article that is not quite
//! linear puts energy there; the floor law sees it as floor it did not drive, and
//! where it is over the floor's reference the law cannot take it out (it can only
//! drive less there, not less than nothing), so the line runs high.

use super::{rnd, words, Check, Severity};
use serde_json::{json, Value};

/// The products the finding names in words, at most.
const NAMED: usize = 6;

/// The level assumed for a second-order product (a harmonic, sum or difference),
/// dB under the tone it comes from (the weaker of two): 10 % of it, what a shaker
/// and amplifier near their rating, or a fixture that rattles, can put there.
pub const SECOND_ORDER_DB: f64 = 20.0;

/// The level assumed for a third-order product (`2a - b`), dB under the weaker
/// tone: about 3 %, since a third-order product is usually well under the second.
pub const THIRD_ORDER_DB: f64 = 30.0;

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

/// The kinds of product the check reads.
#[derive(Debug, Clone, Copy, PartialEq)]
enum Kind {
    Harmonic,
    Sum,
    Difference,
    ThirdOrder,
}

impl Kind {
    fn name(self) -> &'static str {
        match self {
            Kind::Harmonic => "harmonic",
            Kind::Sum => "sum",
            Kind::Difference => "difference",
            Kind::ThirdOrder => "third_order",
        }
    }

    fn assumed_db(self) -> f64 {
        match self {
            Kind::ThirdOrder => THIRD_ORDER_DB,
            _ => SECOND_ORDER_DB,
        }
    }
}

/// One product on one of the floor's lines.
#[derive(Debug, Clone)]
struct Product {
    /// The product's frequency and the line it lands on, Hz.
    hz: f64,
    line_hz: f64,
    kind: Kind,
    /// The tones it comes from: one for a harmonic; for a third-order product the
    /// first is the one doubled.
    of_hz: Vec<f64>,
    /// The (weaker) tone's rms over the floor's reference rms on the line, dB.
    tone_over_floor_db: f64,
    /// The product at its assumed level against the floor's reference, dB.
    product_over_floor_db: f64,
}

impl Product {
    fn words(&self) -> String {
        let f = |x: f64| words(x, 2);
        let from = match (self.kind, self.of_hz.as_slice()) {
            (Kind::Harmonic, [a]) => format!("2 x {}", f(*a)),
            (Kind::Sum, [a, b]) => format!("{} + {}", f(*a), f(*b)),
            (Kind::Difference, [a, b]) => format!("{} - {}", f(*a), f(*b)),
            (Kind::ThirdOrder, [a, b]) if 2.0 * a >= *b => format!("2 x {} - {}", f(*a), f(*b)),
            (Kind::ThirdOrder, [a, b]) => format!("{} - 2 x {}", f(*b), f(*a)),
            _ => String::new(),
        };
        format!("{} Hz ({from} Hz)", f(self.hz))
    }
}

/// `dB over` or `dB under` the reference, never a negative number of either.
fn against_reference(db: f64) -> String {
    if db >= 0.0 {
        format!("{} dB over the reference", words(db, 1))
    } else {
        format!("{} dB under the reference", words(-db, 1))
    }
}

/// `tone_products`: every harmonic (`2f`), sum, difference and third-order
/// product (`2a - b`) of tones that stand still whose line (line `k` at `k df`)
/// lies inside the floor's band and outside every span left out of its average.
/// Each is taken at its assumed level under the tone it comes from
/// ([`SECOND_ORDER_DB`], [`THIRD_ORDER_DB`]) against the floor's reference on that
/// line. A warning when one would put its line past the floor's alarm band
/// (`alarm_hi_db`, the band's upper side); the others are named for information.
/// Pairs where either tone sweeps are counted, not checked: their products move.
/// Two tones that never play at the same time make no product between them.
pub fn tone_products(
    tones: &[Tone],
    band_hz: (f64, f64),
    excluded: &[(f64, f64)],
    df_hz: f64,
    alarm_hi_db: f64,
    floor_psd: &dyn Fn(f64) -> Option<f64>,
) -> Check {
    let mut rows: Vec<Product> = Vec::new();
    let mut moving_pairs = 0usize;
    let mut land = |hz: f64, kind: Kind, of_hz: Vec<f64>, tone_peak: f64| {
        if !(hz > 0.0 && df_hz > 0.0) {
            return;
        }
        let line_hz = (hz / df_hz).round() * df_hz;
        if line_hz < band_hz.0 || line_hz > band_hz.1 {
            return;
        }
        if excluded.iter().any(|&(x, y)| line_hz >= x && line_hz <= y) {
            return;
        }
        let Some(psd) = floor_psd(line_hz).filter(|p| *p > 0.0) else {
            return;
        };
        let line_rms = (psd * df_hz).sqrt();
        let over = 20.0 * ((tone_peak / std::f64::consts::SQRT_2) / line_rms).log10();
        rows.push(Product {
            hz,
            line_hz,
            kind,
            of_hz,
            tone_over_floor_db: over,
            product_over_floor_db: over - kind.assumed_db(),
        });
    };
    for t in tones {
        if let Some(f) = t.fixed() {
            land(2.0 * f, Kind::Harmonic, vec![f], t.peak);
        }
    }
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
            land(lo + hi, Kind::Sum, vec![lo, hi], weaker);
            land(hi - lo, Kind::Difference, vec![hi, lo], weaker);
            land(
                (2.0 * lo - hi).abs(),
                Kind::ThirdOrder,
                vec![lo, hi],
                weaker,
            );
            land(2.0 * hi - lo, Kind::ThirdOrder, vec![hi, lo], weaker);
        }
    }
    rows.sort_by(|x, y| x.hz.total_cmp(&y.hz));
    let values = json!({
        "products": rows.iter().map(|p| json!({
            "hz": rnd(p.hz, 2),
            "line_hz": rnd(p.line_hz, 4),
            "of_hz": p.of_hz.iter().map(|&f| rnd(f, 2)).collect::<Vec<Value>>(),
            "kind": p.kind.name(),
            "tone_over_floor_db": rnd(p.tone_over_floor_db, 1),
            "product_over_floor_db": rnd(p.product_over_floor_db, 1),
            "past_alarm": p.product_over_floor_db > alarm_hi_db,
        })).collect::<Vec<Value>>(),
        "assumed_db": {"second_order": rnd(SECOND_ORDER_DB, 1), "third_order": rnd(THIRD_ORDER_DB, 1)},
        "alarm_db": rnd(alarm_hi_db, 1),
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
                "No harmonic, sum, difference or third-order product of the tones that stand \
                 still lands on the floor's controlled lines.{moving}"
            ),
            values,
        );
    }
    // Said as the assumption it is: the shaker's distortion is not measured.
    let level = format!(
        "if the shaker distorts {} dB under each tone ({} dB for a third-order product)",
        words(SECOND_ORDER_DB, 0),
        words(THIRD_ORDER_DB, 0)
    );
    // The largest first.
    let mut by_size: Vec<&Product> = rows.iter().collect();
    by_size.sort_by(|x, y| y.product_over_floor_db.total_cmp(&x.product_over_floor_db));
    let past: Vec<&Product> = by_size
        .iter()
        .copied()
        .filter(|p| p.product_over_floor_db > alarm_hi_db)
        .collect();
    let plural = |n: usize, one: &'static str, many: &'static str| if n == 1 { one } else { many };
    if past.is_empty() {
        let top = by_size[0];
        return Check::new(
            "tone_products",
            Severity::Info,
            format!(
                "{} distortion product{} of the tones land{} on the floor's controlled lines. \
                 {}, none would pass the floor's alarm band of +{} dB. The largest, {}, \
                 would be {}.{moving}",
                rows.len(),
                plural(rows.len(), "", "s"),
                plural(rows.len(), "s", ""),
                capital(&level),
                words(alarm_hi_db, 1),
                top.words(),
                against_reference(top.product_over_floor_db),
            ),
            values,
        );
    }
    let named: Vec<String> = past
        .iter()
        .take(NAMED)
        .map(|p| {
            format!(
                "{}, {}",
                p.words(),
                against_reference(p.product_over_floor_db)
            )
        })
        .collect();
    let more = past.len().saturating_sub(NAMED);
    let list = if more > 0 {
        format!("{}; and {more} more", named.join("; "))
    } else {
        named.join("; ")
    };
    let rest = rows.len() - past.len();
    let under = if rest > 0 {
        format!(
            " {rest} more product{} land{} on the floor's lines within the alarm band.",
            plural(rest, "", "s"),
            plural(rest, "s", ""),
        )
    } else {
        String::new()
    };
    Check::new(
        "tone_products",
        Severity::Warning,
        format!(
            "Tone distortion could set off the floor's alarm. {}, {} product{} would pass the \
             floor's alarm band of +{} dB, and the floor law cannot remove distortion: \
             {list}.{under}{moving}",
            capital(&level),
            past.len(),
            plural(past.len(), "", "s"),
            words(alarm_hi_db, 1),
        ),
        values,
    )
}

/// The checks of a Mixed Mode run whose identification is done, from its
/// configuration: the core's (`core`) for the tones, the floor and when each part
/// plays, and the derived facts configure returned (`derived`) for the floor's
/// band, the realized line spacing and the spans left out of the floor's average;
/// the floor's own alarm band is the tolerance a product is judged against.
pub fn for_run(
    core: &hertzforge_mixed::MixedConfig,
    derived: &Value,
    frf: Option<&hertzforge_mixed::MixedFrf>,
) -> Vec<Check> {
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
    let alarm_hi_db = core.floor().map_or(f64::INFINITY, |f| f.alarm_db.1);
    let lines = core
        .floor()
        .and_then(|f| f.breakpoints.interpolate(df_hz, band_hz.1).ok());
    let floor_psd = |f: f64| -> Option<f64> {
        let l = lines.as_ref()?;
        let k = ((f - l.f0_hz) / l.df_hz).round();
        (k >= 0.0).then(|| l.psd.get(k as usize).copied()).flatten()
    };
    let mut checks = vec![tone_products(
        &tones,
        band_hz,
        &excluded,
        df_hz,
        alarm_hi_db,
        &floor_psd,
    )];
    if let Some(frf) = frf {
        // The identification is on the core's line grid: line k at k df.
        let gain2 = |f: f64| -> Option<f64> {
            let k = (f / core.df_hz).round();
            if k < 0.0 {
                return None;
            }
            let k = k as usize;
            let trusted = frf.trusted.get(k).copied().unwrap_or(true);
            let g = f64::from(*frf.h_mag2.get(k)?);
            (trusted && g.is_finite() && g > 0.0).then_some(g)
        };
        let mut floor_lines: Vec<(f64, f64)> = Vec::new();
        if let Some(l) = lines.as_ref() {
            for (i, &p) in l.psd.iter().enumerate() {
                let f = l.f0_hz + i as f64 * l.df_hz;
                if f >= band_hz.0 && f <= band_hz.1 {
                    floor_lines.push((f, p));
                }
            }
        }
        let bands: Vec<Band> = core
            .parts
            .iter()
            .zip(motions.iter())
            .filter(|(p, _)| p.enabled)
            .filter_map(|(p, m)| {
                let (PartBody::Narrowband(b), Some(m)) = (&p.body, m) else {
                    return None;
                };
                Some(Band {
                    center_hz: (m.lo_hz, m.hi_hz),
                    level_g2_hz: b.level_g2_hz,
                    edges: [b.width.edges_at(m.lo_hz), b.width.edges_at(m.hi_hz)],
                })
            })
            .collect();
        checks.push(drive_headroom(
            &floor_lines,
            df_hz,
            &tones,
            &bands,
            &gain2,
            core.crest_factor,
            core.limits.drive_vpk_ceiling,
            core.limits.drive_vpk_abort,
        ));
    }
    checks
}

/// The frequencies a part's motion over `span` is read at: a line apart, its ends included.
pub fn places((lo, hi): (f64, f64), df_hz: f64) -> impl Iterator<Item = f64> {
    let steps = (((hi - lo) / df_hz).ceil() as usize).clamp(0, 100_000);
    (0..=steps).map(move |i| (lo + i as f64 * df_hz).min(hi))
}

/// One narrowband as the drive-headroom check reads it.
#[derive(Debug, Clone, PartialEq)]
pub struct Band {
    /// The lowest and highest center its motion reaches, Hz.
    pub center_hz: (f64, f64),
    /// The density it adds over the floor, g^2/Hz at full level.
    pub level_g2_hz: f64,
    /// Its edges at its lowest and at its highest center, Hz.
    pub edges: [(f64, f64); 2],
}

/// `drive_headroom` for Mixed Mode: the peak of the summed drive the
/// identification predicts at full level, against the drive ceiling and the
/// drive abort (both in V pk). The random part (the floor, and each narrowband
/// where it needs the most drive) is its rms over the identified gain times the
/// crest factor; each tone is its peak over the gain at the frequency in its
/// motion that needs the most drive, and the tones add. A warning when the
/// prediction is over the ceiling (the drive is clamped there and the response
/// falls short), and a stronger one when it reaches the abort (a commanded peak
/// at or over the abort ends the run); information otherwise. Lines the
/// identification is not trusted on are left out (`gain2` gives `None`).
#[allow(clippy::too_many_arguments)]
pub fn drive_headroom(
    floor_lines: &[(f64, f64)],
    df_hz: f64,
    tones: &[Tone],
    bands: &[Band],
    gain2: &dyn Fn(f64) -> Option<f64>,
    crest_factor: f64,
    ceiling_vpk: f64,
    abort_vpk: Option<f64>,
) -> Check {
    let unit = "V pk";
    let abort = abort_vpk.unwrap_or(ceiling_vpk);
    // The random part's mean square of drive: the floor, then each band at the
    // place in its motion that needs the most.
    let mut ms: f64 = floor_lines
        .iter()
        .filter_map(|&(f, p)| gain2(f).map(|g| p / g * df_hz))
        .sum();
    for b in bands {
        let mut worst = 0.0f64;
        for (lo, hi) in b.edges {
            let mut f = lo.max(df_hz);
            let mut m = 0.0;
            while f <= hi {
                if let Some(g) = gain2(f) {
                    m += b.level_g2_hz / g * df_hz;
                }
                f += df_hz;
            }
            worst = worst.max(m);
        }
        ms += worst;
    }
    let random_vrms = ms.sqrt();
    let mut tones_vpk = 0.0;
    for t in tones {
        let worst = places(t.freq_hz, df_hz)
            .filter_map(|f| gain2(f).map(|g| t.peak / g.sqrt()))
            .fold(0.0f64, f64::max);
        tones_vpk += worst;
    }
    let predicted = crest_factor * random_vrms + tones_vpk;
    let values = json!({
        "predicted": rnd(predicted, 4),
        "random_vrms": rnd(random_vrms, 4),
        "tones_vpk": rnd(tones_vpk, 4),
        "crest_factor": rnd(crest_factor, 3),
        "ceiling": rnd(ceiling_vpk, 4),
        "abort": rnd(abort, 4),
        "unit": unit,
        "headroom_db": rnd(20.0 * (ceiling_vpk / predicted).log10(), 1),
    });
    if !(predicted.is_finite() && predicted > 0.0) {
        return Check::new(
            "drive_headroom",
            Severity::Warning,
            format!(
                "The identification is not trusted anywhere the test plays, so the drive at full \
                 level cannot be predicted against the drive ceiling of {} {unit}.",
                super::random::sig(ceiling_vpk)
            ),
            values,
        );
    }
    let parts = format!(
        "the random part's {} V rms at a crest factor of {} and the tones' {} V pk",
        super::random::sig(random_vrms),
        super::random::sig(crest_factor),
        super::random::sig(tones_vpk)
    );
    if predicted >= abort {
        Check::new(
            "drive_headroom",
            Severity::Warning,
            format!(
                "The identification predicts a full-level drive peak of {} {unit} ({parts}), at \
                 or over the drive abort of {} {unit}: a commanded peak there ends the run, so it \
                 is likely to abort before or at full level.",
                super::random::sig(predicted),
                super::random::sig(abort)
            ),
            values,
        )
    } else if predicted > ceiling_vpk {
        Check::new(
            "drive_headroom",
            Severity::Warning,
            format!(
                "The identification predicts a full-level drive peak of {} {unit} ({parts}), over \
                 the drive ceiling of {} {unit}: the drive will be clamped at the ceiling and the \
                 response will fall short at full level.",
                super::random::sig(predicted),
                super::random::sig(ceiling_vpk)
            ),
            values,
        )
    } else {
        Check::new(
            "drive_headroom",
            Severity::Info,
            format!(
                "The identification predicts a full-level drive peak of {} {unit} ({parts}), {} dB \
                 under the drive ceiling of {} {unit}.",
                super::random::sig(predicted),
                words(20.0 * (ceiling_vpk / predicted).log10(), 1),
                super::random::sig(ceiling_vpk)
            ),
            values,
        )
    }
}

/// `s` with its first letter in upper case.
fn capital(s: &str) -> String {
    let mut c = s.chars();
    c.next()
        .map(|f| f.to_uppercase().chain(c).collect())
        .unwrap_or_default()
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

    /// The products in a finding, as (line Hz, kind, past the alarm band).
    fn products(c: &Check) -> Vec<(f64, String, bool)> {
        c.values["products"]
            .as_array()
            .unwrap()
            .iter()
            .map(|p| {
                (
                    p["line_hz"].as_f64().unwrap(),
                    p["kind"].as_str().unwrap().to_owned(),
                    p["past_alarm"].as_bool().unwrap(),
                )
            })
            .collect()
    }

    fn product_at(c: &Check, hz: f64) -> &Value {
        c.values["products"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["hz"].as_f64() == Some(hz))
            .unwrap_or_else(|| panic!("no product at {hz}: {:?}", c.values))
    }

    /// On the bench, the floor lines at 43.04, 62.48 and 81.92 Hz ran 6 to 13 dB
    /// high and the floor law aborted. Each is a sum of two of the tones; the
    /// check names all three, and at the assumed level the first two are past the
    /// floor's +3 dB alarm band.
    #[test]
    fn the_tone_sums_that_tripped_the_floor_are_named() {
        let t = tones(1.0);
        let c = tone_products(&t, (15.0, 500.0), &exclusions(&t), 1.0, 3.0, &floor);
        assert_eq!(c.code, "tone_products");
        assert_eq!(c.severity, Severity::Warning, "{}", c.message);
        for f in [43.04, 62.48, 81.92] {
            assert_eq!(product_at(&c, f)["kind"], "sum");
        }
        assert_eq!(product_at(&c, 43.04)["past_alarm"], true);
        assert_eq!(product_at(&c, 62.48)["past_alarm"], true);
        assert!(
            c.message
                .contains("43.04 Hz (19.44 + 23.60 Hz), 6.4 dB over the reference"),
            "{}",
            c.message
        );
        // 38.88 - 19.44 = 19.44 lands on a tone's own span: left out.
        assert!(products(&c).iter().all(|p| p.0 != 19.0), "{:?}", c.values);
    }

    /// A second bench run halved the tones and the run held: the same lines, 6 dB
    /// less exposed, and the three sums within the alarm band.
    #[test]
    fn halving_the_tones_lowers_the_exposure_by_six_db() {
        let full = tones(1.0);
        let half = tones(0.5);
        let a = tone_products(&full, (15.0, 500.0), &exclusions(&full), 1.0, 3.0, &floor);
        let b = tone_products(&half, (15.0, 500.0), &exclusions(&half), 1.0, 3.0, &floor);
        for f in [43.04, 62.48, 81.92] {
            let x = product_at(&a, f)["product_over_floor_db"].as_f64().unwrap();
            let y = product_at(&b, f)["product_over_floor_db"].as_f64().unwrap();
            assert!((x - y - 6.0).abs() < 0.11, "{f}: {x} {y}");
            assert_eq!(product_at(&b, f)["past_alarm"], false, "{f}");
        }
    }

    /// A product near the floor's reference is information; the same product with
    /// a floor 20 dB lower is past the alarm band. The finding says how far over or
    /// under the reference in words, never as a negative number.
    #[test]
    fn a_product_warns_only_past_the_alarm_band() {
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((130.0, 130.0), 1.0),
        ];
        let spans = exclusions(&t);
        // 1 g pk is 0.707 g rms; on 0.01 g^2/Hz lines of 1 Hz (0.1 g rms) the tone
        // stands 17.0 dB over, so a product 20 dB under it is 3.0 dB under.
        let low = tone_products(&t, (20.0, 2000.0), &spans, 1.0, 3.0, &|_| Some(0.01));
        assert_eq!(low.severity, Severity::Info, "{}", low.message);
        assert!(
            low.message.contains("3.0 dB under the reference"),
            "{}",
            low.message
        );
        let high = tone_products(&t, (20.0, 2000.0), &spans, 1.0, 3.0, &|_| Some(0.0001));
        assert_eq!(high.severity, Severity::Warning, "{}", high.message);
        assert!(
            high.message.contains("17.0 dB over the reference"),
            "{}",
            high.message
        );
        for m in [&low.message, &high.message] {
            assert!(!m.contains(" -1") && !m.contains(" -3"), "{m}");
        }
        assert_eq!(against_reference(-3.04), "3.0 dB under the reference");
    }

    /// Harmonics and third-order products are read as well as sums and
    /// differences: 100 and 150 Hz give 2 x 100 - 150 = 50 Hz, 2 x 150 - 100 =
    /// 200 Hz, and harmonics at 200 and 300 Hz.
    #[test]
    fn harmonics_and_third_order_products_are_read() {
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((150.0, 150.0), 1.0),
        ];
        let c = tone_products(&t, (20.0, 2000.0), &exclusions(&t), 1.0, 3.0, &|_| {
            Some(0.0001)
        });
        let p = products(&c);
        let has = |hz: f64, kind: &str| p.iter().any(|x| x.0 == hz && x.1 == kind);
        assert!(has(50.0, "third_order"), "{p:?}");
        assert!(has(200.0, "third_order"), "{p:?}");
        assert!(has(200.0, "harmonic"), "{p:?}");
        assert!(has(300.0, "harmonic"), "{p:?}");
        assert!(has(250.0, "sum"), "{p:?}");
        assert!(c.message.contains("(2 x 100.00 Hz)"), "{}", c.message);
    }

    #[test]
    fn products_outside_the_band_or_on_a_left_out_span_are_not_named() {
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((300.0, 300.0), 1.0),
        ];
        // In a 50 to 350 Hz band: 200 Hz (the difference and a harmonic) is left
        // out, 100 Hz (2 x 100 - 300, in size) is the tone's own span, and every
        // other product is out of the band.
        let spans = [(98.0, 102.0), (198.0, 202.0), (298.0, 302.0)];
        let c = tone_products(&t, (50.0, 350.0), &spans, 1.0, 3.0, &|_| Some(0.01));
        assert_eq!(c.severity, Severity::Info, "{}", c.message);
        assert!(products(&c).is_empty(), "{:?}", c.values);
    }

    /// A span is left out line by line: a product just past a span's edge whose
    /// line lies inside it is left out, and one just inside an edge whose line
    /// lies outside it is not.
    #[test]
    fn a_span_leaves_out_the_line_a_product_lands_on() {
        // 100 + 102.4 = 202.4 Hz lands on the 202 Hz line.
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((102.4, 102.4), 1.0),
        ];
        let mut spans = vec![(95.0, 108.0), (195.0, 199.0), (204.0, 210.0)];
        let on_line = |spans: &[(f64, f64)]| {
            let c = tone_products(&t, (50.0, 350.0), spans, 1.0, 3.0, &|_| Some(0.01));
            products(&c).iter().any(|p| p.0 == 202.0 && p.1 == "sum")
        };
        spans.push((198.0, 202.0));
        assert!(
            !on_line(&spans),
            "202.4 Hz is past 202.0, but its line is not"
        );
        spans.pop();
        spans.push((202.3, 203.0));
        assert!(
            on_line(&spans),
            "202.4 Hz is inside 202.3, but its line is not"
        );
    }

    #[test]
    fn tones_that_never_play_together_make_no_product_between_them() {
        let mut t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((130.0, 130.0), 1.0),
        ];
        let paired = |c: &Check| products(c).iter().filter(|p| p.1 != "harmonic").count();
        let together = tone_products(&t, (20.0, 2000.0), &[], 1.0, 3.0, &|_| Some(0.0001));
        assert!(paired(&together) > 0, "{:?}", together.values);
        t[0].window_s = (0.0, 10.0);
        t[1].window_s = (10.0, f64::INFINITY);
        let apart = tone_products(&t, (20.0, 2000.0), &[], 1.0, 3.0, &|_| Some(0.0001));
        assert_eq!(paired(&apart), 0, "{:?}", apart.values);
        // Each tone's own harmonic is still there.
        assert_eq!(products(&apart).len(), 2, "{:?}", apart.values);
    }

    #[test]
    fn a_sweeping_tone_is_counted_not_checked() {
        let t = vec![
            Tone::new((100.0, 100.0), 1.0),
            Tone::new((200.0, 400.0), 1.0),
        ];
        let c = tone_products(&t, (20.0, 2000.0), &[], 1.0, 3.0, &|_| Some(0.01));
        assert_eq!(c.severity, Severity::Info);
        assert_eq!(c.values["moving_pairs"], 1);
        assert!(c.message.contains("not checked"), "{}", c.message);
    }

    /// A flat gain of 1 g/V: the floor at 0.01 g^2/Hz over 100 lines 1 Hz apart is
    /// 1 V rms of drive, 3 V pk at a crest factor of 3; a 2 g tone is 2 V pk; the sum
    /// 5 V pk. It is information under a 6 V ceiling, a warning that the drive is
    /// clamped over a 4 V ceiling, and a warning that the run will abort when it
    /// reaches the abort.
    #[test]
    fn the_drive_headroom_adds_the_random_peak_and_the_tones() {
        let floor: Vec<(f64, f64)> = (0..100).map(|k| (100.0 + k as f64, 0.01)).collect();
        let tones = [Tone::new((150.0, 150.0), 2.0)];
        let gain = |_f: f64| Some(1.0);
        let c = drive_headroom(&floor, 1.0, &tones, &[], &gain, 3.0, 6.0, Some(8.0));
        assert_eq!(c.severity, Severity::Info, "{}", c.message);
        assert!(
            (c.values["predicted"].as_f64().unwrap() - 5.0).abs() < 1e-3,
            "{:?}",
            c.values
        );
        let c = drive_headroom(&floor, 1.0, &tones, &[], &gain, 3.0, 4.0, Some(8.0));
        assert_eq!(c.severity, Severity::Warning);
        assert!(
            c.message.contains("clamped at the ceiling"),
            "{}",
            c.message
        );
        let c = drive_headroom(&floor, 1.0, &tones, &[], &gain, 3.0, 2.0, Some(4.0));
        assert_eq!(c.severity, Severity::Warning);
        assert!(c.message.contains("abort"), "{}", c.message);
        // Half the gain (|H|^2 0.25) needs twice the drive.
        let half = |_f: f64| Some(0.25);
        let c = drive_headroom(&floor, 1.0, &tones, &[], &half, 3.0, 20.0, None);
        assert!((c.values["predicted"].as_f64().unwrap() - 10.0).abs() < 1e-3);
        // A narrowband 10 Hz wide at 0.1 g^2/Hz adds 1 V^2 to the random part.
        let band = Band {
            center_hz: (150.0, 150.0),
            level_g2_hz: 0.1,
            edges: [(145.0, 154.0), (145.0, 154.0)],
        };
        let c = drive_headroom(&floor, 1.0, &[], &[band], &gain, 3.0, 20.0, None);
        assert!(
            (c.values["random_vrms"].as_f64().unwrap() - 2f64.sqrt()).abs() < 1e-3,
            "{:?}",
            c.values
        );
        // Trusted nowhere: a warning that nothing can be predicted.
        let none = |_f: f64| None;
        let c = drive_headroom(&floor, 1.0, &tones, &[], &none, 3.0, 20.0, None);
        assert_eq!(c.severity, Severity::Warning);
        assert!(c.message.contains("not trusted"), "{}", c.message);
    }
}
