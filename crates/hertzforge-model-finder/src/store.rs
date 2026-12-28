//! The result: an article model of every level the run measured, written through
//! `hertzforge-article-model`.

use crate::config::{at_level, FinderConfig};
use crate::engine::{
    BurstKind, BurstOutcome, Closing, FinderError, LevelRecord, ModelFinder, SurveyRecord,
};
use crate::level::{band_of, rms};
use crate::refusal::Ending;
use crate::shape::{Shaper, Shaping};
use crate::verdict::{Reason, Verdict};
use crate::watch::DOSE_EXPONENTS;
use crate::words;
use hertzforge_article_model::header::*;
use hertzforge_article_model::{ArticleModel, Blocks, ModelError};
use hertzforge_channel_table::{Channel, ChannelTable};
use hertzforge_sdm::{HermitianStack, MatrixStack};
use std::path::Path;

/// The most gauges stored with every pair's cross spectrum. Over it, the gauges that
/// are not controls keep their autospectra alone.
const FULL_GAUGES: usize = 24;
/// What the record says of a burst a person took down by lowering the ceiling.
const LOWERED: &str = "A person lowered the ceiling under the level it was playing.";
const LB_TO_KG: f64 = 0.45359237;
const LBF_TO_N: f64 = 4.4482216152605;
const IN_TO_M: f64 = 0.0254;

/// What the host knows and the run does not.
#[derive(Debug, Clone)]
pub struct Stated {
    pub design: Design,
    pub unit: Option<Unit>,
    pub station: Station,
    pub declared: Option<Declared>,
    pub source: Source,
    /// When the run was armed.
    pub measured: Time,
    pub run: Option<Run>,
    pub software: Software,
    pub parent_model: Option<String>,
    /// On the simulator, the structure it plays.
    pub simulated_structure: Option<String>,
    /// The ceiling a person typed for the article; its highest level is filled in here.
    pub typed: Option<ClimbTypedCeiling>,
}

/// One channel row of the identity, as the channel table has it.
fn row_of(ch: &Channel, role: Role) -> ChannelRow {
    let stated = |s: &str| Some(s.trim().to_owned()).filter(|s| !s.is_empty());
    let a = &ch.analysis;
    let gauge = role != Role::Drive;
    let sensor = Sensor {
        make: stated(&a.make),
        model: stated(&a.model),
        serial: stated(&a.serial_number),
    };
    let quantity = stated(&a.channel_type).filter(|_| gauge);
    // A place is a node, a direction and, for a gauge, a quantity: all or none.
    let place = a.node.zip(stated(&a.direction));
    let place = place.filter(|_| !gauge || quantity.is_some());
    ChannelRow {
        channel: ch.index,
        label: stated(&ch.description).unwrap_or_else(|| ch.index.to_string()),
        node: place.as_ref().map(|p| u64::from(p.0)),
        direction: place.map(|p| p.1),
        role,
        quantity,
        units: if gauge {
            ch.units.name().to_owned()
        } else {
            "V".into()
        },
        polarity: Some(match ch.polarity {
            hertzforge_channel_table::Polarity::Positive => Polarity::Positive,
            hertzforge_channel_table::Polarity::Negative => Polarity::Negative,
        }),
        sensor: (gauge && sensor != Sensor::default()).then_some(sensor),
        sensitivity: gauge.then_some(Sensitivity {
            mv_per_unit: ch.sensitivity_mv_per_eu,
            source: SensitivitySource::NotStated,
            record_sha256: None,
        }),
    }
}

/// The identity's rows in the order of the run's matrices: the gauges, the drives.
/// The setup is checked before, so every channel is in the table.
pub(crate) fn rows(cfg: &FinderConfig, table: &ChannelTable) -> Vec<ChannelRow> {
    let watched = cfg.n_watched();
    let gauges = cfg.gauges();
    let gauges = gauges.iter().enumerate().map(|(i, c)| {
        let role = match i {
            i if i < cfg.controls.len() => Role::Control,
            i if i < watched => Role::Limit,
            _ => Role::Monitor,
        };
        (*c, role)
    });
    let drives = cfg.drives.iter().map(|d| (d.channel_index, Role::Drive));
    let row = |c: u32| table.channels.iter().find(|r| r.index == c);
    gauges
        .chain(drives)
        .filter_map(|(c, role)| row(c).map(|r| row_of(r, role)))
        .collect()
}

fn lines_of(m: &MatrixStack, band: (usize, usize)) -> MatrixStack {
    let (_, r, c) = m.dims();
    let mut out = MatrixStack::zeros(band.1 - band.0, r, c);
    for l in band.0..band.1 {
        out.line_mut(l - band.0).copy_from_slice(m.line(l));
    }
    out
}

impl Reason {
    /// The reason in a sentence, gauges by their channel.
    pub fn words(&self, gauges: &[u32]) -> String {
        let name = |g: &usize| gauges.get(*g).map_or(0, |c| *c);
        match self {
            Reason::BroadChange { gauges } => format!(
                "The response departs from its prediction away from the resonances at {}.",
                words::channels("gauge", &gauges.iter().map(name).collect::<Vec<_>>())
            ),
            Reason::OneGauge { gauge } => {
                format!("Gauge {} departs from its prediction alone.", name(gauge))
            }
            Reason::ResonanceAppeared { f_hz } => {
                format!("A resonance appeared at {f_hz:.2} Hz.")
            }
            Reason::ResonanceGone { f_hz, .. } => {
                format!("The resonance at {f_hz:.2} Hz is gone.")
            }
            Reason::ShiftOverBound {
                mode,
                percent,
                seen,
                found,
            } => {
                let read = if *found { "" } else { NO_PEAK };
                let said = format!(
                    "Resonance {mode} at {:.1} Hz moved {percent:.2} percent in one step, seen \
                     most at gauge {}. {read}",
                    seen.f_hz,
                    name(&seen.gauge)
                );
                said.trim_end().to_owned()
            }
            Reason::PeakOverBound { mode, db, seen } => format!(
                "The peak of resonance {mode} at {:.1} Hz changed by {db:.1} dB in one step, seen \
                 most at gauge {}.",
                seen.f_hz,
                name(&seen.gauge)
            ),
            Reason::TurnedBack {
                mode,
                percent,
                seen,
            } => format!(
                "Resonance {mode} at {:.1} Hz turned back: it moved {percent:.2} percent, against \
                 its last step, seen most at gauge {}.",
                seen.f_hz,
                name(&seen.gauge)
            ),
            Reason::TooMuchScatter { gauge, db } => format!(
                "The step is not judged: the averages at gauge {} scatter by {db:.1} dB.",
                name(gauge)
            ),
            Reason::CoherenceDropped { gauge, from, to } => format!(
                "The coherence of gauge {} fell from {from:.2} to {to:.2}.",
                name(gauge)
            ),
            Reason::ErrorOverBand { gauge, db, band_db } => format!(
                "Gauge {} read {db:.1} dB rms from its prediction, over the {band_db:.1} dB of a \
                 step that is as predicted.",
                name(gauge)
            ),
            Reason::Moved {
                mode,
                percent,
                bound_percent,
            } => format!(
                "Resonance {mode} moved {percent:.2} percent; one step may move it \
                 {bound_percent:.0} percent."
            ),
            Reason::PeakChanged { mode, db, bound_db } => format!(
                "The peak of resonance {mode} changed by {db:.1} dB; one step may change it by \
                 {bound_db:.1} dB."
            ),
            Reason::NotResolved {
                mode,
                f_hz,
                lines,
                frame,
            } => format!(
                "Resonance {mode} at {f_hz:.1} Hz is {lines:.1} lines wide at half power. Whether \
                 its frequency changed in this step can not be judged at this frame. A frame of \
                 {frame} samples or more can tell."
            ),
            Reason::ChangedDuring {
                gauge,
                f_hz,
                frames,
            } => format!(
                "The article changed during the burst, after about {} of its {}: seen most at \
                 gauge {} near {f_hz:.0} Hz.",
                frames.0,
                words::count(frames.1, "frame"),
                name(gauge)
            ),
        }
    }
}

struct Writer<'a> {
    run: &'a ModelFinder,
    typed: Option<&'a ClimbTypedCeiling>,
    blocks: Blocks,
    band: (usize, usize),
    lines: usize,
    df: f64,
    controls: usize,
    gauges: usize,
    drives: usize,
    /// How many gauges, from the first, are stored with every pair.
    full: usize,
}

impl Writer<'_> {
    /// The stored parts of a gauge matrix: its full block, and the rest's autospectra.
    fn gauges(
        &mut self,
        g: &HermitianStack,
        auto: &[f64],
    ) -> Result<(ArrayRef, Option<ArrayRef>), ModelError> {
        let g = band_of(g, self.band);
        let mut block = HermitianStack::zeros(self.lines, self.full);
        for l in 0..self.lines {
            for r in 0..self.full {
                for c in r..self.full {
                    block.set(l, r, c, g.get(l, r, c));
                }
            }
        }
        let whole = self.blocks.hermitian(&block)?;
        if self.full == self.gauges {
            return Ok((whole, None));
        }
        let mut rest = Vec::new();
        for l in self.band.0..self.band.1 {
            rest.extend_from_slice(&auto[l * self.gauges + self.full..(l + 1) * self.gauges]);
        }
        let shape = [self.lines, self.gauges - self.full];
        Ok((whole, Some(self.blocks.f64s(&shape, &rest)?)))
    }

    fn level(
        &mut self,
        index: usize,
        l: &LevelRecord,
        noise: Option<&(ArrayRef, Option<ArrayRef>)>,
        reference_rms: &[f64],
    ) -> Result<Level, ModelError> {
        let cfg = self.run.config();
        let e = &l.measured.est;
        let (response, response_diagonal) = self.gauges(&e.g_cc, &e.auto)?;
        let g_dd = band_of(&e.g_dd, self.band);
        let drive = self.blocks.hermitian(&g_dd)?;
        let cross = self.blocks.matrix(&lines_of(&e.g_rd, self.band))?;
        let d = self.drives;
        let vectors = self.blocks.c64s(&[self.lines, d, d], &l.measured.vectors)?;
        // Every direction is known since the first survey, so one that was carried
        // comes from the level before.
        let source: Vec<i32> = l
            .directions
            .iter()
            .map(|own| index as i32 - i32::from(!own))
            .collect();
        let source = self.blocks.i32s(&[self.lines, d], &source)?;
        let gauge_rms = l.measured.rms(self.df);
        let mean = gauge_rms
            .iter()
            .zip(reference_rms)
            .map(|(x, r)| (x / r).powi(2));
        let overall = 10.0 * (mean.sum::<f64>() / self.controls as f64).log10();
        let shaped = match l.asked_db {
            None => None,
            Some(db) => {
                let step = at_level(&cfg.shape_reference().spec.sdm, db);
                let mut s = Vec::with_capacity(self.lines * self.controls);
                for line in self.band.0..self.band.1 {
                    s.extend((0..self.controls).map(|i| step.get(line, i, i).re));
                }
                Some(self.blocks.f64s(&[self.lines, self.controls], &s)?)
            }
        };
        let mask = self.mask(l.shaping.as_ref())?;
        let resonances = l.resonances().iter().map(|r| {
            // The gauge's largest autospectrum value within the half-power band.
            let reach = (r.f_hz * r.damping_ratio / self.df).ceil() as usize;
            let at = (r.f_hz / self.df).round() as usize;
            let from = at.saturating_sub(reach).clamp(self.band.0, self.band.1 - 1);
            let to = (at + reach + 1).clamp(from + 1, self.band.1);
            let peak = |g: usize| {
                (from..to)
                    .map(|k| e.auto[k * self.gauges + g])
                    .fold(0.0, f64::max)
            };
            Resonance {
                mode: r.mode,
                f_hz: r.f_hz,
                damping_ratio: r.damping_ratio,
                f_error_hz: Some(r.error_hz),
                peak_response: (0..self.gauges).map(|g| Some(peak(g))).collect(),
            }
        });
        let resonances = resonances.collect();
        let shape_reference = cfg.shape_reference();
        Ok(Level {
            reached: Reached {
                statistic: ReachedStatistic::BandRms,
                gauges: gauge_rms.into_iter().map(Some).collect(),
                overall_db: Some(overall),
            },
            asked_db: l.asked_db,
            signal: Signal {
                kind: match l.asked_db {
                    None => SignalKind::RandomSurvey,
                    Some(_) => SignalKind::RandomShaped,
                },
                shaped_to: l.asked_db.map(|_| shape_reference.name.clone()),
                reference_sha256: l.asked_db.and_then(|_| shape_reference.sha256.clone()),
                spectrum: shaped,
                seed: Some(l.seed.to_string()),
                peak_factor: None,
                ramp_s: None,
            },
            law: l.law.clone(),
            drive_rms_v: {
                let diagonal: Vec<f64> = (0..self.lines)
                    .flat_map(|k| (0..d).map(move |j| (k, j)))
                    .map(|(k, j)| g_dd.get(k, j, j).re)
                    .collect();
                rms(&diagonal, d, (0, self.lines), self.df)
            },
            time_at_level_s: l.time_s,
            time_basis: TimeBasis::Measured,
            limit_mask: Some(mask),
            resonances: Some(resonances),
            delay: None,
            random: Some(Random {
                frames: e.frames as u64,
                noise_frames: self.run.noise().map(|n| n.frames as u64),
                overlap: 0.5,
                window: Window::Hann,
                delay: Delay {
                    aligned_s: self.run.lag_s(),
                    fitted_s: l.fit.map(|f| f.fitted_s),
                    strength: l.fit.map(|f| f.strength),
                    applied_s: l.applied_s,
                },
                direction_floor: Some(cfg.burst.direction_floor),
                matrices: Matrices {
                    response,
                    response_diagonal,
                    drive,
                    cross,
                    noise: noise.map(|n| n.0.clone()),
                    noise_diagonal: noise.and_then(|n| n.1.clone()),
                    directions: Some(vectors),
                    direction_source: Some(source),
                },
            }),
            sine_windows: None,
            pulse: None,
        })
    }

    /// Where a response limit lowered the drive, a column for each limit in force.
    fn mask(&mut self, shaping: Option<&Shaping>) -> Result<ArrayRef, ModelError> {
        let watched = self.run.config().n_watched();
        let columns = watched + self.drives;
        let mut mask = vec![0u8; self.lines * columns];
        if let Some(s) = shaping {
            for l in 0..self.lines {
                if let Some(g) = s.limited_by[self.band.0 + l] {
                    mask[l * columns + g] = 1;
                }
            }
        }
        self.blocks.u8s(&[self.lines, columns], &mask)
    }

    fn limits(&mut self) -> Result<Limits, ModelError> {
        let cfg = self.run.config();
        let watched = cfg.n_watched();
        let gauges = cfg.gauges();
        let mut response = Vec::new();
        for (i, channel) in gauges.iter().take(watched).enumerate() {
            let at = |l: usize| self.run.full_level_limit()[l * watched + i];
            let line = |l: usize| Some(at(l)).filter(|x| x.is_finite()).unwrap_or(f64::NAN);
            let spectrum: Vec<f64> = (self.band.0..self.band.1).map(line).collect();
            response.push(ResponseLimit {
                channel: *channel,
                statistic: LimitStatistic::Psd,
                value: None,
                spectrum: Some(self.blocks.f64s(&[self.lines], &spectrum)?),
            });
        }
        let drive = cfg.drives.iter().map(|d| DriveLimit {
            channel: d.channel_index,
            statistic: LimitStatistic::BandRms,
            value: d.ceiling_vrms,
        });
        Ok(Limits {
            response,
            drive: drive.collect(),
        })
    }

    fn climb(&mut self, stated: &Stated) -> Result<Climb, ModelError> {
        let cfg = self.run.config();
        let gauges = cfg.gauges();
        let mut bursts = Vec::new();
        for b in self.run.bursts() {
            let mut shaped = vec![0u8; self.lines * Shaper::ALL.len()];
            for (k, s) in Shaper::ALL.into_iter().enumerate() {
                for l in b.shaping.lines(s) {
                    shaped[(l - self.band.0) * Shaper::ALL.len() + k] = 1;
                }
            }
            let acted = shaped.contains(&1);
            let shaped = match acted {
                true => Some(self.blocks.u8s(&[self.lines, Shaper::ALL.len()], &shaped)?),
                false => None,
            };
            let (outcome, stage_db) = match &b.outcome {
                BurstOutcome::Completed => (ClimbOutcome::Completed, Some(0.0)),
                BurstOutcome::Held { stage_db, .. } => (ClimbOutcome::Held, Some(*stage_db)),
                BurstOutcome::Cut { stage_db, .. } => (ClimbOutcome::Cut, Some(*stage_db)),
                BurstOutcome::Refused(_) => (ClimbOutcome::Refused, None),
                BurstOutcome::Overloaded(_) => (ClimbOutcome::Overloaded, None),
                BurstOutcome::Stopped | BurstOutcome::Lowered { .. } => {
                    (ClimbOutcome::Stopped, None)
                }
            };
            let reasons: Vec<String> = match (&b.outcome, &b.verdict) {
                (BurstOutcome::Refused(why), _) => why.iter().map(ToString::to_string).collect(),
                (BurstOutcome::Lowered { .. }, _) => vec![LOWERED.to_owned()],
                (_, Some(v)) => v.reasons.iter().map(|r| r.words(&gauges)).collect(),
                _ => Vec::new(),
            };
            bursts.push(ClimbBurst {
                asked_db: b.asked_db,
                kind: match b.kind {
                    BurstKind::Ladder => ClimbBurstKind::Ladder,
                    BurstKind::HalfStep => ClimbBurstKind::HalfStep,
                    BurstKind::Retry => ClimbBurstKind::Retry,
                },
                outcome,
                stage_db,
                level: b.level,
                // An article that gave nothing at all has no nearest line.
                worst: b
                    .worst
                    .filter(|w| w.at.over_db.is_finite())
                    .map(|w| ClimbWorst {
                        channel: gauges[w.at.gauge],
                        f_hz: w.at.line as f64 * self.df,
                        over_db: w.at.over_db,
                        frames: w.frames as u64,
                    }),
                over_limit: b.dose.map(|d| ClimbOverLimit {
                    time_s: d.over_s,
                    exponents: DOSE_EXPONENTS.to_vec(),
                    equivalent_s: d.equivalent_s.to_vec(),
                }),
                shaped,
                verdict: b.verdict.as_ref().map(|v| ClimbVerdict {
                    step: match v.verdict {
                        Verdict::AsPredicted => ClimbStep::AsPredicted,
                        Verdict::Smooth => ClimbStep::Smooth,
                        Verdict::Abrupt => ClimbStep::Abrupt,
                        Verdict::NotJudged => ClimbStep::NotJudged,
                    },
                    error_db: v
                        .error_rms_db
                        .iter()
                        .map(|x| Some(*x).filter(|x| x.is_finite()))
                        .collect(),
                }),
                reasons: (!reasons.is_empty()).then_some(reasons),
            });
        }
        let survey = |part, s: &SurveyRecord| ClimbExposure {
            part,
            burst: None,
            time_s: s.time_s,
            ceiling_s: s.ceiling_s,
        };
        let opening = self.run.opening().iter();
        let mut exposure: Vec<ClimbExposure> = opening
            .map(|s| survey(ClimbPart::OpeningSurvey, s))
            .collect();
        for (i, b) in self.run.bursts().iter().enumerate() {
            exposure.push(ClimbExposure {
                part: ClimbPart::Burst,
                burst: Some(i),
                time_s: b.time_s,
                ceiling_s: b.ceiling_s,
            });
        }
        for (s, _) in self.run.closings() {
            exposure.push(survey(ClimbPart::ClosingSurvey, s));
        }
        exposure.extend(
            self.run
                .unfinished()
                .iter()
                .map(|(part, s)| survey(*part, s)),
        );
        let p = &cfg.protections;
        Ok(Climb {
            ceiling_share: cfg.ceiling_share,
            ladder_db: cfg.ladder_db.clone(),
            exposure_budget_s: Some(self.run.budget_s()),
            protections: ClimbProtections {
                measured_limit: p.measured_limit.map(|m| ClimbMeasuredLimit {
                    false_cut: m.false_cut,
                    early_db: Some(m.early_db),
                    move_shift: Some(m.move_shift),
                    move_db: Some(m.move_db),
                    quick_db: m.quick_db,
                    frame_db: m.frame_db,
                    cut_db: m.cut_db,
                    hold_db: m.hold_db,
                }),
                widened_dips: p.widened_dips.map(|w| ClimbWidenedDips {
                    shift: w.shift,
                    slack_db: w.slack_db,
                }),
                neighbor_bound: p.neighbor_bound.map(|n| ClimbNeighborBound {
                    octaves: n.octaves,
                    over_db: n.over_db,
                }),
                growth_cap_db: cfg.growth_cap_db,
            },
            bursts,
            exposure,
            ended: match self.run.ending() {
                Some(Ending::Completed | Ending::NotReached { .. }) => ClimbEnd::Completed,
                Some(Ending::Budget { .. } | Ending::MostBursts { .. }) => ClimbEnd::Budget,
                Some(Ending::Refused(_)) => ClimbEnd::Refused,
                Some(
                    Ending::FarOver(_)
                    | Ending::GaugeFell(_)
                    | Ending::EndedAtHold
                    | Ending::CeilingLowered
                    | Ending::Stopped
                    | Ending::Failed(_),
                )
                | None => ClimbEnd::Stopped,
            },
            closing_state: self.run.closing().map(Closing::state),
            simulated_structure: stated.simulated_structure.clone(),
            typed_ceiling: self.typed.cloned().map(|t| ClimbTypedCeiling {
                highest_share: self
                    .run
                    .highest_played()
                    .map(|db| cfg.ceiling_share * 10f64.powf(db / 20.0)),
                ..t
            }),
            notes: Some(self.run.notes().to_vec()).filter(|n| !n.is_empty()),
        })
    }

    fn station_limits(&self) -> Vec<StationLimit> {
        let drives = self.run.config().drives.iter();
        drives
            .map(|d| {
                let s = d.shaker.as_ref();
                StationLimit {
                    channel: d.channel_index,
                    source: StationLimitSource::Entered,
                    shaker: s.map(|s| s.name.clone()).filter(|n| !n.trim().is_empty()),
                    voltage_peak_v: Some(d.peak_v),
                    voltage_rms_v: Some(d.ceiling_vrms),
                    force_random_rms_n: s
                        .and_then(|s| s.force_random.as_ref())
                        .map(|r| r.value * LBF_TO_N),
                    force_sine_peak_n: s
                        .and_then(|s| s.force_sine.as_ref())
                        .map(|r| r.value * LBF_TO_N),
                    force_shock_peak_n: s
                        .and_then(|s| s.force_shock.as_ref())
                        .map(|r| r.value * LBF_TO_N),
                    velocity_peak_m_per_s: s
                        .and_then(|s| s.max_velocity_ips.as_ref())
                        .map(|r| r.value * IN_TO_M),
                    stroke_peak_to_peak_m: s
                        .and_then(|s| s.max_displacement_in_pp.as_ref())
                        .map(|r| r.value * IN_TO_M),
                    moving_mass_kg: Some(d.moving_mass.armature_lb * LB_TO_KG).filter(|m| *m > 0.0),
                }
            })
            .collect()
    }
}

impl ModelFinder {
    /// Write what the run measured into the folder `dir`, which must hold no model.
    /// The run must be over or held, with both opening surveys done.
    pub fn store(&self, dir: &Path, stated: &Stated) -> Result<ArticleModel, FinderError> {
        let not_yet = |words: &str| Err(FinderError::BadState(words.into()));
        if !self.idle() {
            return not_yet("the run is still going");
        }
        let (Some(repeat), [first, second]) = (self.repeat_reading(), self.opening()) else {
            return not_yet("there is no model without both opening surveys");
        };
        let failed = |e: ModelError| FinderError::Numbers(format!("the model was not stored: {e}"));
        let cfg = self.config();
        let band = self.band();
        let lc = self.loop_config();
        let (gauges, controls) = (cfg.gauges().len(), cfg.controls.len());
        let full = if gauges <= FULL_GAUGES {
            gauges
        } else {
            controls
        };
        let mut w = Writer {
            run: self,
            typed: stated.typed.as_ref(),
            blocks: Blocks::new(),
            band,
            lines: band.1 - band.0,
            df: lc.df(),
            controls,
            gauges,
            drives: cfg.drives.len(),
            full,
        };
        let reference = &cfg.shape_reference().spec;
        let reference_rms: Vec<f64> = (0..controls)
            .map(|i| {
                let p = (band.0..band.1).map(|l| reference.sdm.get(l, i, i).re);
                (p.sum::<f64>() * w.df).sqrt()
            })
            .collect();
        let noise = match self.noise() {
            Some(e) => Some(w.gauges(&e.g_cc, &e.auto).map_err(failed)?),
            None => None,
        };
        let mut levels = Vec::new();
        for (i, l) in self.levels().iter().enumerate() {
            levels.push(
                w.level(i, l, noise.as_ref(), &reference_rms)
                    .map_err(failed)?,
            );
        }
        let largest = |x: &mut dyn Iterator<Item = Option<f64>>| x.flatten().reduce(f64::max);
        let highest = Highest {
            overall_db: largest(&mut levels.iter().map(|l| l.reached.overall_db))
                .unwrap_or(f64::NEG_INFINITY),
            gauges: (0..gauges)
                .map(|g| largest(&mut levels.iter().map(|l| l.reached.gauges[g])))
                .collect(),
        };
        let limits = w.limits().map_err(failed)?;
        let climb = w.climb(stated).map_err(failed)?;
        let time = |unix: f64| Time {
            unix,
            utc_offset_s: stated.measured.utc_offset_s,
        };
        let survey = |s: &SurveyRecord, level| Survey {
            started: time(s.started_unix),
            time_at_level_s: s.time_s - s.entry_s,
            level,
        };
        let channel = |i: usize| cfg.gauges()[i];
        let header = Header {
            format: String::new(),
            format_minor: 0,
            content_hash: String::new(),
            binary: Binary::default(),
            convention: String::new(),
            identity: Identity {
                design: stated.design.clone(),
                unit: stated.unit.clone(),
                setup: Setup {
                    channels: self.channel_rows().to_vec(),
                    station: stated.station.clone(),
                    transformations: None,
                    declared: stated.declared.clone(),
                },
            },
            provenance: Provenance {
                source: stated.source,
                made_by: MadeBy::ModelFinder,
                measured: stated.measured.clone(),
                run: stated.run.clone(),
                software: stated.software.clone(),
                parent_model: stated.parent_model.clone(),
                seed_model: None,
                converted_from: None,
            },
            grid: Grid {
                df_hz: lc.df(),
                lines: lc.nbins(),
                band: [band.0, band.1],
                sample_rate_hz: lc.fs_hz,
                frame_length: lc.nfft,
            },
            storage: Storage {
                form: if full == gauges {
                    StorageForm::Full
                } else {
                    StorageForm::Partial
                },
                full_gauges: (0..full).map(channel).collect(),
                diagonal_gauges: (full..gauges).map(channel).collect(),
                timing_level: 0,
            },
            level_reference: LevelReference {
                description: format!(
                    "The highest reference of the series, \"{}\", at full level",
                    cfg.shape_reference().name
                ),
                rms: reference_rms,
                reference_sha256: cfg.shape_reference().sha256.clone(),
            },
            levels,
            limits: Some(limits),
            station_limits: Some(w.station_limits()),
            surveys: Surveys {
                reference_level: 0,
                opening: Some([survey(first, Some(0)), survey(second, None)]),
                repeat_reading: Some(repeat.clone()),
                gates: self.gates(),
                closing: self.closing().map(|c| survey(&c.last().0, None)),
                closing_reading: self.closing().and_then(|c| c.last().1.reading.clone()),
            },
            validity: Validity {
                band: [band.0, band.1],
                highest,
            },
            climb: Some(climb),
        };
        hertzforge_article_model::write(dir, header, w.blocks).map_err(failed)
    }
}
