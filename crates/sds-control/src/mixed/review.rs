//! Mixed Mode's identification review: the drive and the responses the identification predicts
//! at the schedule's last level, from the background, the narrowbands and the tones together, as
//! the rows, marks and sentences every closed-loop test type's review has ([`crate::review`], in
//! Random's words).
//!
//! The article is taken to be linear. A part that moves is taken where each reading is largest
//! over its motion, and every part as playing at once. Where the identification is not trusted
//! for a part, the rows say which part is left out, and give no whole number.
//! Nothing here changes what the run does.

use super::view::{LiveChannel, PartFacts};
use crate::prerun::mixed::places;
use crate::pulse::review::say;
use crate::random::review as words_of;
use crate::random::view::LiveChannel as ReviewChannel;
use crate::review::{words, Drive, Mark, Review};
use hertzforge_channel_table::{AbortLimits, Channel};
use hertzforge_mixed::band::band_weights;
use hertzforge_mixed::{MixedConfig, MixedFrf, Motion, NarrowbandPart, PartBody, TonePart};
use hertzforge_random::service::review::{
    axes_rms, axis_gain2, Answer, ChannelPrediction, ControlPrediction, DrivePrediction, Measured,
    Response, SysidReview, AXES, PEAK_TIME_S,
};

/// The part of the background's lines, or of a tone's motion, without a trusted response from
/// which what it adds is not predicted.
const UNKNOWN_PART: f64 = 0.1;

/// What the run controls on, identified or taken from a stored model.
#[derive(Debug, Clone, Copy)]
pub struct Plant<'a> {
    /// By line from 0 Hz.
    pub frf: &'a MixedFrf,
    pub df_hz: f64,
    /// The background's lines, the end left out.
    pub band: (usize, usize),
    /// How far under its limit each limited channel stays, by line, before any limit acts.
    pub margins: &'a [(u32, Vec<(f64, f64)>)],
    /// Each channel's own response to the drive.
    pub heard: &'a [(u32, Measured)],
    pub held_model: bool,
}

impl Plant<'_> {
    fn gain2(&self, k: usize) -> Option<f64> {
        let g = f64::from(*self.frf.h_mag2.get(k)?);
        (g.is_finite() && g > 0.0).then_some(g)
    }

    fn trusted(&self, k: usize) -> bool {
        self.frf.trusted.get(k).copied().unwrap_or(false) && self.gain2(k).is_some()
    }

    fn line(&self, hz: f64) -> usize {
        (hz / self.df_hz).round().max(0.0) as usize
    }
}

/// A tone: the drive it needs over its motion.
struct Tone<'a> {
    part: &'a TonePart,
    name: String,
    /// Line, hertz and volts peak, where the identification is trusted.
    at: Vec<(usize, f64, f64)>,
    /// Places of its motion it is not trusted at, and of how many.
    unknown: usize,
    places: usize,
    span: (f64, f64),
}

impl Tone<'_> {
    fn known(&self) -> bool {
        !self.at.is_empty() && self.unknown as f64 <= UNKNOWN_PART * self.places as f64
    }

    fn volts(&self) -> f64 {
        self.at.iter().map(|a| a.2).fold(0.0, f64::max)
    }

    fn named(&self) -> String {
        let (lo, hi) = self.span;
        if lo < hi {
            format!("{} ({} to {} Hz)", self.name, words(lo), words(hi))
        } else {
            format!("{} ({} Hz)", self.name, words(lo))
        }
    }
}

/// A narrowband: what it adds to the background's drive on a line it covers whole, V²/Hz, and
/// the share of each line it covers at each place of its motion.
struct Band<'a> {
    part: &'a NarrowbandPart,
    name: String,
    adds: Vec<f64>,
    /// The first line and the weights from it.
    at: Vec<(usize, Vec<f64>)>,
}

impl Band<'_> {
    /// The most it adds at any place of its motion to a reading `per` line.
    fn most(&self, per: impl Fn(usize) -> f64) -> f64 {
        (self.at.iter())
            .map(|(from, w)| {
                (w.iter().enumerate())
                    .map(|(i, w)| w * self.adds[from + i] * per(from + i))
                    .sum::<f64>()
            })
            .fold(0.0, f64::max)
    }
}

/// The random part of the drive at the review's level.
struct Random<'a> {
    /// The background alone, V²/Hz by line.
    floor: Vec<f64>,
    bands: Vec<Band<'a>>,
    /// Lines a limit holds down.
    limited: Vec<bool>,
}

impl Random<'_> {
    fn vrms(&self, df_hz: f64) -> f64 {
        let floor: f64 = self.floor.iter().sum();
        let bands: f64 = self.bands.iter().map(|b| b.most(|_| 1.0)).sum();
        ((floor + bands) * df_hz).sqrt()
    }

    fn scale(&mut self, by: f64) {
        let bands = self.bands.iter_mut().flat_map(|b| &mut b.adds);
        self.floor.iter_mut().chain(bands).for_each(|d| *d *= by);
    }
}

/// The background's reference by line at full level.
fn reference(core: &MixedConfig, plant: &Plant<'_>) -> Option<Vec<f64>> {
    let mut at = vec![0.0; plant.frf.h_mag2.len()];
    let top = plant.band.1.checked_sub(1)? as f64 * plant.df_hz;
    let lines = core
        .floor()?
        .breakpoints
        .interpolate(plant.df_hz, top)
        .ok()?;
    for (k, p) in at
        .iter_mut()
        .enumerate()
        .take(plant.band.1)
        .skip(plant.band.0)
    {
        *p = lines.psd.get(k).copied().unwrap_or(0.0);
    }
    Some(at)
}

/// The noise of the controls together, as the run averages them.
fn control_noise(core: &MixedConfig, plant: &Plant<'_>) -> Vec<f64> {
    let mut out = vec![0.0; plant.frf.h_mag2.len()];
    let controls = &core.control.channels;
    let total: f64 = controls.iter().map(|c| c.weight).sum();
    for c in controls {
        if let Some((_, m)) = plant.heard.iter().find(|h| h.0 == c.channel_index) {
            for (o, n) in out.iter_mut().zip(&m.noise) {
                *o += n * c.weight / total;
            }
        }
    }
    out
}

fn random_part<'a>(
    core: &'a MixedConfig,
    name: &dyn Fn(&str) -> String,
    motions: &[Option<Motion>],
    plant: &Plant<'_>,
    (reference, noise): (&[f64], &[f64]),
    level2: f64,
) -> Random<'a> {
    let (lo, hi) = plant.band;
    let lines = reference.len();
    let volts = |k: usize, density: f64| plant.gain2(k).map_or(0.0, |g| density * level2 / g);
    let mut limited = vec![false; lines];
    // The drive before a limit acts, as the margins read it: each band over all it covers.
    let mut asked: Vec<f64> = (0..lines).map(|k| volts(k, reference[k])).collect();
    let mut bands = Vec::new();
    for (p, m) in core.parts.iter().zip(motions) {
        let (PartBody::Narrowband(b), Some(m), true) = (&p.body, m, p.enabled) else {
            continue;
        };
        let mut w = vec![0.0; lines];
        let covers = (b.width.edges_at(m.lo_hz).0, b.width.edges_at(m.hi_hz).1);
        band_weights(0.0, plant.df_hz, covers.0, covers.1, &mut w);
        for k in lo..hi {
            asked[k] += w[k] * volts(k, b.level_g2_hz);
        }
        let at = places((m.lo_hz, m.hi_hz), plant.df_hz)
            .map(|center| {
                let (a, z) = b.width.edges_at(center);
                let from = plant.line(a).clamp(lo, hi);
                let to = (plant.line(z) + 1).clamp(from, hi);
                let mut w = vec![0.0; to - from];
                band_weights(from as f64 * plant.df_hz, plant.df_hz, a, z, &mut w);
                (from, w)
            })
            .collect();
        bands.push(Band {
            part: b,
            name: name(&p.id),
            adds: (0..lines).map(|k| volts(k, b.level_g2_hz)).collect(),
            at,
        });
    }
    let mut most = vec![f64::INFINITY; lines];
    for (hz, under_db) in plant.margins.iter().flat_map(|m| &m.1) {
        let k = plant.line(*hz);
        if k < lines && !under_db.is_nan() {
            most[k] = most[k].min(asked[k] * 10f64.powf(under_db / 10.0));
        }
    }
    // The loop brings the response and its noise together to the reference.
    let mut floor: Vec<f64> = (0..lines)
        .map(|k| volts(k, (reference[k] - noise[k] / level2).max(0.0)))
        .collect();
    for k in lo..hi {
        for b in &mut bands {
            let held = (floor[k] + b.adds[k]).min(most[k]);
            limited[k] |= held < floor[k] + b.adds[k];
            b.adds[k] = (held - floor[k]).max(0.0);
        }
        limited[k] |= floor[k] > most[k];
        floor[k] = floor[k].min(most[k]);
    }
    Random {
        floor,
        bands,
        limited,
    }
}

fn tones<'a>(
    core: &'a MixedConfig,
    name: &dyn Fn(&str) -> String,
    motions: &[Option<Motion>],
    plant: &Plant<'_>,
    level: f64,
) -> Vec<Tone<'a>> {
    (core.parts.iter().zip(motions))
        .filter_map(|(p, m)| {
            let (PartBody::Tone(t), Some(m), true) = (&p.body, m, p.enabled) else {
                return None;
            };
            let span = (m.lo_hz, m.hi_hz);
            let (mut at, mut unknown, mut all) = (Vec::new(), 0, 0);
            for hz in places(span, plant.df_hz) {
                let k = plant.line(hz);
                all += 1;
                match (plant.gain2(k), t.amplitude.g_pk_at(hz)) {
                    (Some(g), Some(a)) if plant.trusted(k) => {
                        at.push((k, hz, a * level / g.sqrt()))
                    }
                    _ => unknown += 1,
                }
            }
            Some(Tone {
                part: t,
                name: name(&p.id),
                at,
                unknown,
                places: all,
                span,
            })
        })
        .collect()
}

/// The background against its bands. A line a limit holds down never ends the run on its low
/// side.
fn control(
    core: &MixedConfig,
    plant: &Plant<'_>,
    random: &Random<'_>,
    (reference, noise): (&[f64], &[f64]),
    (level_db, level2): (f64, f64),
) -> ControlPrediction {
    let (alarm, abort) = core
        .floor()
        .map_or(((0.0, 0.0), (0.0, 0.0)), |f| (f.alarm_db, f.abort_db));
    let judged = core.level_switches.at(level_db);
    let mut out = ControlPrediction {
        lines: 0,
        unknown_lines: 0,
        alarm_lines: 0,
        abort_lines: 0,
        abort_at: core.limits.max_lines_out + 1,
        worst: None,
    };
    for k in (plant.band.0..plant.band.1).filter(|&k| reference[k] > 0.0) {
        out.lines += 1;
        let Some(g) = plant.gain2(k).filter(|_| plant.trusted(k)) else {
            out.unknown_lines += 1;
            continue;
        };
        let reads = g * random.floor[k] + noise[k];
        let db = 10.0 * (reads / (reference[k] * level2)).log10();
        let outside = |b: (f64, f64)| db > b.1 || (db < -b.0 && !random.limited[k]);
        let aborts = judged.aborts && outside(abort);
        if aborts || (judged.alarms && outside(alarm)) {
            out.alarm_lines += 1;
            out.abort_lines += usize::from(aborts);
            if out.worst.is_none_or(|(_, w)| db.abs() > w.abs()) {
                out.worst = Some((k as f64 * plant.df_hz, db));
            }
        }
    }
    out
}

/// What the run is predicted to do on the channel table's `rows`, its parts named by `facts`;
/// `None` when there is no background to predict from.
pub fn review(
    core: &MixedConfig,
    facts: &[PartFacts],
    rows: &[Channel],
    channels: &[LiveChannel],
    plant: Plant<'_>,
) -> Option<Review> {
    let level_db = core.schedule.table_db.last().copied().unwrap_or(0.0);
    let (level, level2) = (10f64.powf(level_db / 20.0), 10f64.powf(level_db / 10.0));
    let name = |id: &str| {
        (facts.iter().find(|f| f.id == id)).map_or_else(|| id.to_owned(), |f| f.name.clone())
    };
    let motions = core.motions().ok()?;
    let reference = reference(core, &plant)?;
    let noise = control_noise(core, &plant);
    let on = (&reference[..], &noise[..]);
    let mut random = random_part(core, &name, &motions, &plant, on, level2);
    let tones = tones(core, &name, &motions, &plant, level);

    // The random part's own drive limit takes all of it down together.
    let random_asked = random.vrms(plant.df_hz);
    let held = core.limits.drive_ceiling_vrms.filter(|c| random_asked > *c);
    if let Some(c) = held {
        random.scale((c / random_asked).powi(2));
    }
    let random_v = random.vrms(plant.df_hz);
    let control = control(core, &plant, &random, on, (level_db, level2));

    // The tones have what the random part's peak leaves them under the drive limit.
    let tones_v: f64 = tones.iter().map(Tone::volts).sum();
    let ceiling = core.limits.drive_vpk_ceiling;
    let peak_asked = core.crest_factor * random_v + tones_v;
    let room = (ceiling - core.crest_factor * random_v).max(0.0);
    let share = if peak_asked > ceiling && tones_v > 0.0 {
        room / tones_v
    } else {
        1.0
    };

    let limited: Vec<u32> = plant.margins.iter().map(|m| m.0).collect();
    let predicted = (channels.iter())
        .filter_map(|c| {
            let m = &plant.heard.iter().find(|h| h.0 == c.index)?.1;
            let limit = (plant.margins.iter().find(|l| l.0 == c.index))
                .and_then(|l| crate::limit_review::prediction(&l.1));
            let row = rows.iter().find(|r| r.index == c.index);
            let mut p = channel(core, c, row, m, &plant, &random, &tones, share);
            p.limit = limit;
            Some(p)
        })
        .collect();
    let found = SysidReview {
        level_db,
        // said below, with the tones
        drive: DrivePrediction {
            vrms: 0.0,
            asked_vrms: 0.0,
            ceiling_vrms: f64::INFINITY,
            at_ceiling: false,
            abort_vrms: None,
        },
        control,
        channels: predicted,
    };
    let inputs: Vec<ReviewChannel> = channels
        .iter()
        .map(|c| ReviewChannel {
            index: c.index,
            description: c.description.clone(),
            role: c.role,
            rms: None,
            unit: c.unit.clone(),
            overload: false,
        })
        .collect();
    let mut review = words_of::review(&found, &inputs, &limited, plant.held_model);

    let missing = missing(&found.control, &tones);
    held_down(
        core,
        &mut review,
        &tones,
        &random,
        share,
        (random_v / random_asked).powi(2),
    );
    for row in &mut review.rows {
        let known = plant.margins.iter().find(|m| m.0 == row.channel);
        if known.is_some_and(|m| crate::limit_review::prediction(&m.1).is_none()) {
            say(row, Mark::Check, crate::limit_review::NOT_KNOWN);
        }
        if row.limited && !tones.is_empty() && row.mark != Mark::Dead {
            say(
                row,
                Mark::Plain,
                "Its limit holds the background and the narrowbands down, never a tone",
            );
        }
        if let (Some(what), Some(rms), Some(peak)) = (&missing, row.rms, row.peak) {
            let unit = row.unit.clone();
            (row.rms, row.peak) = (None, None);
            say(
                row,
                Mark::Check,
                format!(
                    "Not predicted whole: {what}. The rest comes to {} {unit} rms and peaks to {} {unit}",
                    words(rms),
                    words(peak)
                ),
            );
        }
    }

    let total = (random_v.powi(2) + (share * tones_v).powi(2) / 2.0).sqrt();
    review.drive = Some(drive(
        core,
        (random_asked, random_v),
        (peak_asked, total),
        missing.as_deref(),
    ));
    let moves = (motions.iter().zip(&core.parts))
        .any(|(m, p)| p.enabled && m.as_ref().is_some_and(|m| m.lo_hz < m.hi_hz));
    if !tones.is_empty() || !random.bands.is_empty() {
        review.basis +=
            " The background, the narrowbands and the tones are added as playing at once";
        review.basis += if moves {
            ", each that moves where it is largest."
        } else {
            "."
        };
    }
    Some(review)
}

/// What is left out of the whole for want of a trusted response, in words.
fn missing(control: &ControlPrediction, tones: &[Tone<'_>]) -> Option<String> {
    let mut what: Vec<String> = Vec::new();
    if control.unknown_lines as f64 > UNKNOWN_PART * control.lines as f64 {
        what.push(format!(
            "the background on {} of its {} lines",
            control.unknown_lines, control.lines
        ));
    }
    what.extend(tones.iter().filter(|t| !t.known()).map(Tone::named));
    let last = what.pop()?;
    Some(if what.is_empty() {
        format!("{last} has too little coherence")
    } else {
        format!("{} and {last} have too little coherence", what.join(", "))
    })
}

/// Say on the controls each part the drive limits are predicted to hold under its own bands:
/// every tone at `share` of its amplitude, the narrowbands at `power` of theirs.
fn held_down(
    core: &MixedConfig,
    review: &mut Review,
    tones: &[Tone<'_>],
    random: &Random<'_>,
    share: f64,
    power: f64,
) {
    let tones = (tones.iter().filter(|t| !t.at.is_empty())).map(|t| {
        (
            t.named(),
            20.0 * share.log10(),
            t.part.alarm_db,
            t.part.abort_db,
        )
    });
    let bands = (random.bands.iter()).map(|b| {
        (
            b.name.clone(),
            10.0 * power.log10(),
            b.part.alarm_db,
            b.part.abort_db,
        )
    });
    let judged = core.level_switches.at(review.level_db);
    for (name, db, alarm, abort) in tones.chain(bands) {
        let (mark, which) = if judged.aborts && db < -abort.0 {
            (Mark::Abort, "abort")
        } else if judged.alarms && db < -alarm.0 {
            (Mark::Alarm, "alarm")
        } else {
            continue;
        };
        let by = if db.is_finite() {
            format!("{:.1} dB under its level", -db)
        } else {
            "down to nothing".into()
        };
        for row in review.rows.iter_mut().filter(|r| r.control) {
            say(
                row,
                mark,
                format!("{name}: the drive limit is predicted to hold it {by}, outside its {which} band"),
            );
        }
    }
}

/// The drive: the random part's volts rms as asked and as held, then the whole's peak as asked
/// and its rms.
fn drive(
    core: &MixedConfig,
    (random_asked, random_v): (f64, f64),
    (peak_asked, total): (f64, f64),
    missing: Option<&str>,
) -> Drive {
    let l = &core.limits;
    let ceiling = l.drive_vpk_ceiling;
    let abort = l.drive_vpk_abort.unwrap_or(ceiling);
    let mut found: Vec<(Mark, String)> = Vec::new();
    if peak_asked >= abort {
        found.push((
            Mark::Abort,
            format!(
                "The test asks for {} V peak; the run ends at {} V peak",
                words(peak_asked),
                words(abort)
            ),
        ));
    } else if peak_asked > ceiling {
        found.push((
            Mark::Alarm,
            format!(
                "The test asks for {} V peak; the drive limit holds it at {} V peak",
                words(peak_asked),
                words(ceiling)
            ),
        ));
    }
    if let Some(at) = l.drive_abort_vrms.filter(|at| random_v >= *at) {
        found.push((
            Mark::Abort,
            format!(
                "The background and narrowbands are predicted to reach their {} V rms abort limit",
                words(at)
            ),
        ));
    }
    if random_v < random_asked {
        found.push((
            Mark::Alarm,
            format!(
                "The background and narrowbands ask for {} V rms; their drive limit holds them at \
                 {} V rms",
                words(random_asked),
                words(random_v)
            ),
        ));
    }
    let whole = missing.is_none();
    if let Some(what) = missing {
        found.push((
            Mark::Check,
            format!(
                "Not predicted whole: {what}. The rest needs {} V peak",
                words(peak_asked)
            ),
        ));
    }
    found.sort_by_key(|f| f.0);
    Drive {
        vrms: if whole { total } else { f64::NAN },
        peak_v: Some(if whole {
            peak_asked.min(ceiling)
        } else {
            f64::NAN
        }),
        ceiling_v: Some(ceiling),
        mark: found.first().map_or(Mark::Plain, |f| f.0),
        flags: found.into_iter().map(|f| f.1).collect(),
    }
}

/// One input at the predicted drive: the random part and its own noise, with every tone on top.
#[allow(clippy::too_many_arguments)]
fn channel(
    core: &MixedConfig,
    c: &LiveChannel,
    row: Option<&Channel>,
    m: &Measured,
    plant: &Plant<'_>,
    random: &Random<'_>,
    tones: &[Tone<'_>],
    share: f64,
) -> ChannelPrediction {
    let df = plant.df_hz;
    let mut out = ChannelPrediction {
        channel: c.index,
        control: c.role == "control",
        limit: None,
        answer: m.answer,
        snr_db: m.snr_db,
        rms: None,
        peak: None,
        limits_reached: Vec::new(),
        over_range: None,
        overloaded: c.overload,
    };
    if m.gain.is_empty() {
        return out;
    }
    let gain = |k: usize| m.gain.get(k).copied().unwrap_or(0.0);
    let psd: Vec<f64> = (0..random.floor.len())
        .map(|k| gain(k) * random.floor[k] + m.noise.get(k).copied().unwrap_or(0.0))
        .collect();
    let bands = |of: &dyn Fn(usize) -> f64| -> f64 {
        let each = random.bands.iter().map(|b| b.most(|k| gain(k) * of(k)));
        each.sum::<f64>() * df
    };
    let (lo, hi) = plant.band;
    let inband = psd[lo..hi].iter().sum::<f64>() * df;
    let rms = (inband + bands(&|_| 1.0)).max(0.0).sqrt();
    if !rms.is_finite() {
        return out;
    }
    let floor = axes_rms(&psd, df);
    let mut axes = [0.0; 3];
    let mut tones_pk = [0.0; 3];
    for (i, (_, order, scale)) in AXES.into_iter().enumerate() {
        let of = |k: usize| axis_gain2((k as f64 * df).max(df), order, scale);
        axes[i] = (floor[i].powi(2) + bands(&of)).sqrt();
        tones_pk[i] = tones
            .iter()
            .map(|t| {
                // A tone held by the drive limit is held where it needs the most.
                let most = share * t.volts();
                (t.at.iter())
                    .map(|&(k, hz, v)| {
                        v.min(most) * (gain(k).max(0.0) * axis_gain2(hz, order, scale)).sqrt()
                    })
                    .fold(0.0, f64::max)
            })
            .sum();
    }
    // Each tone's own largest, for the rms; the orders above give the peaks.
    let tones_ms: f64 = tones
        .iter()
        .map(|t| {
            let most = share * t.volts();
            (t.at.iter())
                .map(|&(k, _, v)| v.min(most).powi(2) * gain(k).max(0.0) / 2.0)
                .fold(0.0, f64::max)
        })
        .sum();
    out.rms = Some((rms * rms + tones_ms).sqrt());
    let no_monitor = row
        .filter(|_| !core.limits.kinematic_monitor)
        .map(|r| Channel {
            abort: AbortLimits {
                accel_g: None,
                velocity_ips: None,
                displacement_mil: None,
            },
            ..r.clone()
        });
    Response {
        rms,
        axes_rms: axes,
        tones_pk,
        top_hz: hi as f64 * df,
        seconds: core
            .full_level_duration_s
            .filter(|s| *s > 0.0)
            .unwrap_or(PEAK_TIME_S),
        clip_sigma: core.limits.drive_clip_sigma,
    }
    .judge(
        &mut out,
        no_monitor.as_ref().or(row),
        core.limits.overload_fraction,
    );
    // Dead is said by its answer alone.
    debug_assert!(out.answer != Answer::Dead);
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mixed::config::parse;
    use hertzforge_channel_table::ChannelTable;
    use serde_json::{json, Value};

    const DF: f64 = 2.0;
    const LINES: usize = 1025;
    /// 0.01 g²/Hz from 100 Hz up to 1100 Hz: 10 g² on an article of 10 g per volt is 0.3162 V rms.
    const BAND: (usize, usize) = (50, 550);
    const FLOOR_VRMS: f64 = 0.316_227_766;

    fn rows() -> ChannelTable {
        let row = |index: u32, role: &str| {
            let drive = role == "drive";
            json!({
                "index": index, "enabled": true, "description": role, "role": role,
                "physical": null, "interface": "single_ended", "iepe_bias_v": null,
                "units": if drive { "V" } else { "g" }, "sensitivity_mv_per_eu": 100,
                "range_max": if drive { 10 } else { 100 }, "polarity": "positive",
                "control_group": null,
                "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
            })
        };
        crate::table::parse_rows(&json!([
            row(1, "control"),
            row(2, "drive"),
            row(3, "monitor")
        ]))
        .unwrap()
    }

    /// The floor with one 5 g tone at 300 Hz, `limits` on the drive.
    fn told(limits: Value) -> MixedConfig {
        let config = json!({
            "title": "Review",
            "parts": [
                {"id": "floor", "kind": "floor",
                 "breakpoints": [{"freq_hz": 100, "psd_g2_hz": 0.01},
                                 {"freq_hz": 1100, "psd_g2_hz": 0.01}]},
                {"id": "t1", "kind": "tone", "amplitude_g": 5,
                 "schedule": {"kind": "fixed", "freq_hz": 300}}
            ],
            "acquisition": {"fs_hz": 4096, "n_pts": 2048, "n_avg": 8},
            "schedule": {"mode": "auto", "levels": [{"db": 0}], "full_level_s": 60},
            "control": {"law": {"floor": {"id": "hinv"}, "tones": {"id": "servo_blend"}}},
            "limits": limits
        });
        parse(&config).unwrap().to_core(&rows()).unwrap()
    }

    /// The review on an article of 10 g per volt at every channel, trusted but for `lost` lines.
    fn on(core: &MixedConfig, lost: std::ops::Range<usize>) -> Review {
        let frf = MixedFrf {
            h_mag2: vec![100.0; LINES],
            coherence: vec![1.0; LINES],
            trusted: (0..LINES).map(|k| !lost.contains(&k)).collect(),
            band_coherence: 1.0,
            trusted_frac: 1.0,
            lag_frames: 0,
        };
        let m = Measured {
            answer: Answer::Heard,
            snr_db: Some(40.0),
            gain: vec![100.0; LINES],
            noise: vec![0.0; LINES],
        };
        let heard = [(1, m.clone()), (3, m)];
        let table = rows();
        let inputs: Vec<LiveChannel> = [(1, "control"), (3, "monitor")]
            .map(|(index, role)| LiveChannel {
                index,
                description: role.into(),
                role,
                rms: None,
                unit: "g".into(),
                overload: false,
            })
            .into();
        let plant = Plant {
            frf: &frf,
            df_hz: DF,
            band: BAND,
            margins: &[],
            heard: &heard,
            held_model: false,
        };
        review(core, &[], &table.channels, &inputs, plant).unwrap()
    }

    /// Mutation: leave `tones_ms` out of a channel's rms.
    #[test]
    fn a_row_and_the_drive_hold_the_floor_and_the_tone_together() {
        let core = told(json!({"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}));
        let r = on(&core, 0..0);
        let control = &r.rows[0];
        // 10 g² of floor and 12.5 g² of tone
        assert!((control.rms.unwrap() - 22.5f64.sqrt()).abs() < 0.01);
        // the tone's whole 5 g on top of what the floor peaks to, several times its 3.162 g rms
        let over = (control.peak.unwrap() - 5.0) / 10f64.sqrt();
        assert!((3.0..6.0).contains(&over), "{over}");
        assert_eq!(control.mark, Mark::Ok, "{:?}", control.flags);
        let d = r.drive.unwrap();
        let peak = core.crest_factor * FLOOR_VRMS + 0.5;
        assert!((d.peak_v.unwrap() - peak).abs() < 1e-3, "{d:?}");
        assert!((d.vrms - (0.1f64 + 0.125).sqrt()).abs() < 1e-3, "{d:?}");
        assert_eq!((d.mark, d.flags.len()), (Mark::Plain, 0));
    }

    /// Mutation: take `share` as 1 whatever the ceiling.
    #[test]
    fn a_tone_the_drive_ceiling_holds_under_its_abort_band_is_an_abort() {
        // The floor's peak leaves the tone 0.05 V of the 0.5 V it needs: 20 dB under.
        let core = told(json!({"drive_vpk_ceiling": 1, "drive_vpk_abort": 8}));
        let ceiling = core.crest_factor * FLOOR_VRMS + 0.05;
        let core = told(json!({"drive_vpk_ceiling": ceiling, "drive_vpk_abort": 8}));
        let r = on(&core, 0..0);
        let control = &r.rows[0];
        assert_eq!(control.mark, Mark::Abort, "{:?}", control.flags);
        let said = control.flags.join(". ");
        assert!(said.contains("20.0 dB under its level"), "{said}");
        // the floor is whole, the tone a tenth
        assert!((control.rms.unwrap() - 10.125f64.sqrt()).abs() < 0.01);
        let d = r.drive.unwrap();
        assert_eq!(d.mark, Mark::Alarm, "{d:?}");
        assert!((d.peak_v.unwrap() - ceiling).abs() < 1e-3, "{d:?}");
        let core = told(json!({"drive_vpk_ceiling": 1.2, "drive_vpk_abort": 1.3}));
        assert_eq!(on(&core, 0..0).drive.unwrap().mark, Mark::Abort);
    }

    /// A tone where the identification is not trusted is said to be left out, and no whole
    /// number stands for the rest. Mutation: `missing` left out of `review`.
    #[test]
    fn a_tone_without_a_trusted_response_is_said_and_gives_no_whole_number() {
        let core = told(json!({"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}));
        let r = on(&core, 148..153);
        for row in &r.rows {
            assert_eq!((row.rms, row.peak), (None, None));
            assert_eq!(row.mark, Mark::Check);
            let said = row.flags.join(". ");
            assert!(
                said.contains("t1 (300 Hz) has too little coherence"),
                "{said}"
            );
            assert!(said.contains("comes to 3.16 g rms"), "{said}");
        }
        let d = r.to_json()["drive"].clone();
        assert!(d["rms_v"].is_null() && d["peak_v"].is_null(), "{d}");
        assert_eq!(d["mark"], "check", "{d}");
        // Half the floor lost is said of the floor.
        let r = on(&core, 300..550);
        let said = r.rows[0].flags.join(". ");
        assert!(
            said.contains("the background on 250 of its 500 lines"),
            "{said}"
        );
    }
}
