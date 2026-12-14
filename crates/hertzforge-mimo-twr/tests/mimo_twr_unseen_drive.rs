//! The unseen drive's guard, read before every play and stopped before it is
//! sent: on a setup with more drives than controls, the drive the controls
//! do not see and all drive outside the band; on a square or tall setup, the
//! drive outside the band alone. A probe adds unseen drive to `matrix`'s,
//! growing every play: as one tone it is stopped by its share of the drive's
//! energy, as a narrow band by its peak.

mod common;

use common::station::Station;
use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    ChannelRole, EngineError, LadderMode, MimoTwrConfig, MimoTwrEngine, MimoTwrLawFactory, Outcome,
    Phase, RestTaper, RunState, TripKind, UnseenHoldChoice,
};
use hertzforge_mimo_twr_laws::{UnseenProbe, UnseenProbeFactory};
use hertzforge_module_abi::StationClass;
use std::sync::Arc;

const WIDE: TwrStructure = TwrStructure::Wide3x6;

/// The wide structure, every drive's ceiling 1.0 V, the guard at its
/// defaults.
fn wide_config(mode: LadderMode) -> MimoTwrConfig {
    let r = reference(WIDE, SECTION, 11);
    let mut cfg = config(WIDE, &r, "matrix");
    for c in cfg.channels.iter_mut() {
        if c.role == ChannelRole::Drive {
            c.ceiling_vpk = Some(1.0);
        }
    }
    cfg.ladder.mode = mode;
    cfg
}

fn probed(probe: UnseenProbe) -> Arc<dyn MimoTwrLawFactory> {
    Arc::new(UnseenProbeFactory::new(builtin("matrix"), probe))
}

/// One tone of unseen drive at 300 Hz, from 0.05 V and half as much again
/// every play: drive along the model's null vector, growing play over
/// play.
const TONE: UnseenProbe = UnseenProbe {
    from_hz: 300.0,
    lines: 1,
    first_v: 0.05,
    growth: 1.5,
};

/// 64 adjacent lines from 300 Hz, in phase on the first drive at the
/// record's middle: little energy for its peak.
const BAND: UnseenProbe = UnseenProbe {
    from_hz: 300.0,
    lines: 64,
    first_v: 0.002,
    growth: 1.5,
};

fn engine(cfg: MimoTwrConfig, law: Arc<dyn MimoTwrLawFactory>, st: &Station) -> MimoTwrEngine {
    let s = WIDE;
    let mut e = MimoTwrEngine::new(cfg, Arc::new(reference(s, SECTION, 11)), law, whole).unwrap();
    e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
        .unwrap();
    e.identify().unwrap();
    widen_held(&mut e);
    e
}

/// Answer a prediction hold by widening each held control's gate just over
/// what is out of its reach.
fn widen_held(e: &mut MimoTwrEngine) {
    let Some(p) = e.prediction().cloned() else {
        return;
    };
    if !p.held {
        return;
    }
    let answers: Vec<hertzforge_mimo_twr::HoldAnswer> = p
        .controls
        .iter()
        .filter(|c| c.held)
        .map(|c| hertzforge_mimo_twr::HoldAnswer {
            channel: c.channel.clone(),
            choice: hertzforge_mimo_twr::HoldChoice::WidenTolerance {
                gate_pct: c.out_of_reach_pct() + 0.5,
            },
        })
        .collect();
    e.resolve_hold(&answers).unwrap();
}

/// Play the manual ladder, up a rung on every pass, until a play is
/// refused: the refusal.
fn play_until_refused(e: &mut MimoTwrEngine) -> EngineError {
    for _ in 0..60 {
        if e.state().1 == Phase::Holding {
            e.advance().unwrap();
        }
        if let Err(err) = e.play() {
            return err;
        }
    }
    panic!("never refused:\n{}", plays_line(e));
}

fn starts(st: &Station) -> usize {
    st.log.lock().unwrap().starts
}

fn readings_line(e: &MimoTwrEngine) -> String {
    e.reports()
        .iter()
        .map(|r| {
            let u = r.unseen_drive.as_ref().unwrap();
            format!(
                "#{} {} dB: share {:.3} %, peak {:.3} %",
                r.play_index,
                r.rung_db,
                u.share_pct,
                u.worst_peak().0
            )
        })
        .collect::<Vec<_>>()
        .join("\n")
}

/// No drive the station played carried unseen drive over a stop, and none
/// was refused by its ceiling.
fn played_within_the_stops(e: &MimoTwrEngine) {
    for r in e.reports() {
        let u = r.unseen_drive.as_ref().expect("a wide play is read");
        assert!(u.share_pct <= 20.0, "#{}: {u:?}", r.play_index);
        assert!(u.worst_peak().0 <= 25.0, "#{}: {u:?}", r.play_index);
        assert!(
            r.trip.as_ref().is_none_or(|t| t.kind != TripKind::DriveVpk),
            "#{}: {:?}",
            r.play_index,
            r.trip
        );
    }
}

#[test]
fn mimo_twr_the_probe_s_unseen_drive_is_stopped_before_it_is_sent_and_the_run_holds() {
    let st = Station::new(station(WIDE));
    let mut e = engine(wide_config(LadderMode::Manual), probed(TONE), &st);
    let err = play_until_refused(&mut e);
    eprintln!("{err}\n{}\n{}", plays_line(&e), readings_line(&e));
    assert_eq!(err.reason(), "unseen_drive", "{err}");
    assert_eq!(e.state(), (RunState::Held, Phase::UnseenDriveHold));
    let hold = e.unseen_hold().cloned().expect("the hold");
    assert!(
        matches!(hold.trip.kind, TripKind::UnseenShare | TripKind::UnseenPeak),
        "{hold:?}"
    );
    assert!(hold.trip.value > hold.trip.bound, "{hold:?}");
    assert!(e.reports().len() >= 2, "the probe played before it grew");
    played_within_the_stops(&e);
    // The refused play was not sent, and nothing more is while it holds.
    let sent = starts(&st);
    assert!(err.to_string().contains("was not sent"), "{err}");
    assert_eq!(e.play().unwrap_err().reason(), "wrong_state");
    assert_eq!(starts(&st), sent);
    e.resolve_unseen_hold(UnseenHoldChoice::End).unwrap();
    let end = e.end().cloned().unwrap();
    assert_eq!(end.outcome, Outcome::SafeStop, "{}", end.detail);
    assert_eq!(end.reason, "unseen_drive");
    assert_eq!(end.trip.as_ref().map(|t| t.kind), Some(hold.trip.kind));
    assert_eq!(starts(&st), sent);
    let calls: Vec<_> = e
        .record()
        .unseen_holds
        .iter()
        .map(|h| (h.play_index, h.answer))
        .collect();
    assert_eq!(calls, vec![(hold.play_index, Some(UnseenHoldChoice::End))]);
}

#[test]
fn mimo_twr_the_probe_on_the_automatic_ladder_ends_the_run_safe_at_its_rung() {
    let st = Station::new(station(WIDE));
    let mut e = engine(wide_config(LadderMode::Auto), probed(TONE), &st);
    let end = e.run_to_end().unwrap();
    eprintln!(
        "{:?} {}: {}\n{}\n{}",
        end.outcome,
        end.reason,
        end.detail,
        plays_line(&e),
        readings_line(&e)
    );
    assert_eq!(end.outcome, Outcome::SafeStop, "{}", end.detail);
    assert_eq!(end.reason, "unseen_drive");
    let t = end.trip.clone().unwrap();
    assert!(matches!(
        t.kind,
        TripKind::UnseenShare | TripKind::UnseenPeak
    ));
    assert!(end.detail.contains("was not sent"), "{}", end.detail);
    played_within_the_stops(&e);
    // Every play that was sent is a report: the refused one was not.
    assert_eq!(starts(&st), played_before_runs(&e) + e.reports().len());
}

#[test]
fn mimo_twr_a_narrow_band_of_unseen_drive_trips_the_peak_stop_under_the_share_stop() {
    let st = Station::new(station(WIDE));
    let mut e = engine(wide_config(LadderMode::Manual), probed(BAND), &st);
    let err = play_until_refused(&mut e);
    eprintln!("{err}\n{}\n{}", plays_line(&e), readings_line(&e));
    assert_eq!(err.reason(), "unseen_drive", "{err}");
    let hold = e.unseen_hold().cloned().expect("the hold");
    let reading = hold.reading.clone().expect("read");
    // The peak stopped it while the share was far under its own stop.
    assert_eq!(hold.trip.kind, TripKind::UnseenPeak, "{hold:?}");
    assert!(hold.trip.value > 25.0);
    assert!(reading.share_pct < 20.0, "{reading:?}");
    assert!(hold.trip.channel.is_some());
    played_within_the_stops(&e);
}

/// Drive outside the band, at DC and just above the band's top (2000 Hz on
/// the wide structure), half as much again every play: the model is not
/// trusted to split it there, so all of it counts as unseen, and it is
/// stopped before it is sent, on either ladder. Above the band the simulated
/// structure does respond to it (its null there is not the model's), so that
/// probe starts at 0.08 V rather than 0.05 V, to reach the stop before the
/// error's own guards see it.
#[test]
fn mimo_twr_drive_at_dc_and_just_above_the_band_is_stopped_before_it_is_sent() {
    for (from_hz, first_v) in [(0.0, 0.05), (2010.0, 0.08)] {
        let probe = UnseenProbe {
            from_hz,
            first_v,
            ..TONE
        };
        let st = Station::new(station(WIDE));
        let mut e = engine(wide_config(LadderMode::Manual), probed(probe), &st);
        let err = play_until_refused(&mut e);
        eprintln!(
            "{from_hz} Hz: {err}\n{}\n{}",
            plays_line(&e),
            readings_line(&e)
        );
        assert_eq!(err.reason(), "unseen_drive", "{from_hz} Hz: {err}");
        assert_eq!(e.state(), (RunState::Held, Phase::UnseenDriveHold));
        let hold = e.unseen_hold().cloned().expect("the hold");
        assert!(hold.trip.value >= hold.trip.bound, "{hold:?}");
        played_within_the_stops(&e);
        let sent = starts(&st);
        assert_eq!(e.play().unwrap_err().reason(), "wrong_state");
        assert_eq!(starts(&st), sent);

        let st = Station::new(station(WIDE));
        let mut e = engine(wide_config(LadderMode::Auto), probed(probe), &st);
        let end = e.run_to_end().unwrap();
        eprintln!(
            "{from_hz} Hz: {:?} {}: {}",
            end.outcome, end.reason, end.detail
        );
        assert_eq!(
            end.outcome,
            Outcome::SafeStop,
            "{from_hz} Hz: {}",
            end.detail
        );
        assert_eq!(end.reason, "unseen_drive", "{from_hz} Hz: {}", end.detail);
        played_within_the_stops(&e);
        assert_eq!(starts(&st), played_before_runs(&e) + e.reports().len());
    }
}

#[test]
fn mimo_twr_an_unseen_drive_alarm_is_raised_recorded_and_changes_nothing() {
    // The tone reads 4.8, 10.0 and 19.9 % on its first three plays: the
    // second and the third are over the 5 % alarm and under the 20 % stop.
    let st = Station::new(station(WIDE));
    let mut e = engine(wide_config(LadderMode::Manual), probed(TONE), &st);
    let _ = play_until_refused(&mut e);
    eprintln!("{}\n{}", plays_line(&e), readings_line(&e));
    let reports = e.reports().to_vec();
    assert!(reports.len() >= 3, "{}", plays_line(&e));
    let mut alarmed = 0;
    for r in &reports {
        let u = r.unseen_drive.as_ref().unwrap();
        let share: Vec<_> = r
            .alarms
            .iter()
            .filter(|t| t.kind == TripKind::UnseenShare)
            .collect();
        if u.share_pct >= 5.0 {
            alarmed += 1;
            assert_eq!(share.len(), 1, "#{}: {:?}", r.play_index, r.alarms);
            assert_eq!((share[0].value, share[0].bound), (u.share_pct, 5.0));
        } else {
            assert!(share.is_empty(), "#{}: {:?}", r.play_index, r.alarms);
        }
        // An alarm is not a trip: the play was judged as any other.
        assert!(r.trip.is_none(), "#{}: {:?}", r.play_index, r.trip);
    }
    assert!(alarmed >= 2, "{}", readings_line(&e));
    // The play after the first alarm was sent: the alarm changed nothing.
    let first = reports
        .iter()
        .position(|r| !r.alarms.is_empty())
        .expect("an alarm");
    assert!(first + 1 < reports.len(), "{}", plays_line(&e));
    // The alarms are in the run's record, play by play.
    let record = e.record();
    assert_eq!(record.plays.len(), reports.len());
    for (a, b) in record.plays.iter().zip(&reports) {
        assert_eq!(a.alarms, b.alarms);
    }
    let json = serde_json::to_string(&record.plays).unwrap();
    assert!(json.contains("\"unseen_share\""), "{json}");
}

/// `matrix`'s drive with a tone added on the first drive at `hz` (snapped to
/// the record's line spacing; 0 is a steady offset), `first_v` on the seed
/// and `growth` times more on every later call. Not along a null vector:
/// on a square or tall setup there is none, and in band the controls see it.
struct ToneFactory {
    inner: Arc<dyn MimoTwrLawFactory>,
    hz: f64,
    first_v: f64,
    growth: f64,
    /// Set every line of the inner law's answer outside the band, DC
    /// included, to zero before the tone is added, so the answer's drive
    /// outside the band is the tone alone, whatever the inner law carried
    /// from the drive in force.
    band_only: bool,
}
struct ToneLaw {
    inner: Box<dyn hertzforge_mimo_twr::MimoTwrLaw + Send>,
    drives: usize,
    w: f64,
    amp: f64,
    growth: f64,
    /// The band's record lines, first and last, when the answer is set to
    /// the band before the tone is added.
    band_lines: Option<(usize, usize)>,
}

impl MimoTwrLawFactory for ToneFactory {
    fn build(
        &self,
        setup: &hertzforge_mimo_twr::Setup,
    ) -> Result<Box<dyn hertzforge_mimo_twr::MimoTwrLaw + Send>, hertzforge_mimo_twr::LawFault>
    {
        let df = setup.fs_hz / setup.record_len as f64;
        let f = (self.hz / df).round() * df;
        Ok(Box::new(ToneLaw {
            inner: self.inner.build(setup)?,
            drives: setup.drives,
            w: std::f64::consts::TAU * f / setup.fs_hz,
            amp: self.first_v,
            growth: self.growth,
            band_lines: self.band_only.then(|| {
                (
                    ((setup.band_lo_hz / df).ceil() as usize).max(1),
                    (setup.band_hi_hz / df).floor() as usize,
                )
            }),
        }))
    }
    fn describe(&self) -> hertzforge_mimo_twr::LawDescriptor {
        self.inner.describe()
    }
    fn manifest(&self) -> hertzforge_mimo_twr::LawManifest {
        self.inner.manifest()
    }
    fn kind(&self) -> hertzforge_mimo_twr::LawKind {
        self.inner.kind()
    }
}

impl ToneLaw {
    /// The first drive's span of the call's drive (drives are laid out one
    /// after another) takes the tone; the next call's is larger.
    fn add(&mut self, out: &mut hertzforge_mimo_twr::PlayOutputs) {
        use hertzforge_mimo_twr::law_math::spectrum::{channels_irfft, channels_rfft};
        let n = out.drive.len() / self.drives;
        if let Some((lo, hi)) = self.band_lines {
            let lines = n / 2 + 1;
            let mut spec = channels_rfft(&out.drive, self.drives, n).unwrap();
            for (k, v) in spec.iter_mut().enumerate() {
                if !(lo..=hi).contains(&(k % lines)) {
                    *v = hertzforge_sdm::C64::new(0.0, 0.0);
                }
            }
            out.drive = channels_irfft(&spec, self.drives, n).unwrap();
        }
        for (t, x) in out.drive.iter_mut().take(n).enumerate() {
            *x += self.amp * (self.w * t as f64).cos();
        }
        self.amp *= self.growth;
    }
}

impl hertzforge_mimo_twr::MimoTwrLaw for ToneLaw {
    fn name(&self) -> &str {
        self.inner.name()
    }
    fn seed(
        &mut self,
        inputs: &hertzforge_mimo_twr::PlayInputs<'_>,
        out: &mut hertzforge_mimo_twr::PlayOutputs,
    ) -> Result<(), hertzforge_mimo_twr::LawFault> {
        self.inner.seed(inputs, out)?;
        self.add(out);
        Ok(())
    }
    fn iterate(
        &mut self,
        inputs: &hertzforge_mimo_twr::PlayInputs<'_>,
        out: &mut hertzforge_mimo_twr::PlayOutputs,
    ) -> Result<(), hertzforge_mimo_twr::LawFault> {
        self.inner.iterate(inputs, out)?;
        self.add(out);
        Ok(())
    }
}

fn tone(hz: f64, first_v: f64, growth: f64) -> Arc<dyn MimoTwrLawFactory> {
    Arc::new(ToneFactory {
        inner: builtin("matrix"),
        hz,
        first_v,
        growth,
        band_only: false,
    })
}

/// `matrix`'s answer set to the band, and a tone of `v` volts at `hz` on
/// the first drive every call: the answer's drive outside the band is that
/// tone and nothing else.
fn known_tone(hz: f64, v: f64) -> Arc<dyn MimoTwrLawFactory> {
    Arc::new(ToneFactory {
        inner: builtin("matrix"),
        hz,
        first_v: v,
        growth: 1.0,
        band_only: true,
    })
}

/// `s` identified and through its prediction, under `law`, every drive's
/// ceiling 1.0 V, on `mode`, with `cfg_edit` applied.
fn engine_on(
    s: TwrStructure,
    mode: LadderMode,
    law: Arc<dyn MimoTwrLawFactory>,
    st: &Station,
    cfg_edit: impl Fn(&mut MimoTwrConfig),
) -> MimoTwrEngine {
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    for c in cfg.channels.iter_mut() {
        if c.role == ChannelRole::Drive {
            c.ceiling_vpk = Some(1.0);
        }
    }
    cfg.ladder.mode = mode;
    cfg_edit(&mut cfg);
    let mut e = MimoTwrEngine::new(cfg, Arc::new(r), law, whole).unwrap();
    e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
        .unwrap();
    e.identify().unwrap();
    widen_held(&mut e);
    e
}

fn readings_of(e: &MimoTwrEngine) -> String {
    e.reports()
        .iter()
        .map(|r| {
            let u = r.unseen_drive.as_ref().expect("every play is read");
            format!(
                "#{} {} dB: share {:.3e} %, peak {:.3e} %",
                r.play_index,
                r.rung_db,
                u.share_pct,
                u.worst_peak().0
            )
        })
        .collect::<Vec<_>>()
        .join("\n")
}

/// The square and tall setups, with as many controls as drives or more.
const NOT_WIDE: [TwrStructure; 2] = [TwrStructure::Linear4x4, TwrStructure::Tall6x3];

/// On a square or tall setup, drive outside the band (a steady offset, and a
/// tone just above the band's top), growing half as much again every play,
/// is stopped before it is sent at the guard's defaults, on either ladder:
/// the manual run holds and nothing more is sent; the automatic run ends
/// safe. Every play that was sent read within the stops. Above the band the
/// simulated structure responds to the tone, so it starts at 0.12 V rather
/// than 0.05 V, to reach the stop before the error's own guards see it.
#[test]
fn mimo_twr_drive_outside_the_band_is_stopped_before_it_is_sent_on_square_and_tall_setups() {
    for s in NOT_WIDE {
        for (hz, first_v) in [(0.0, 0.05), (s.band_hz().1 + 10.0, 0.12)] {
            let law = || tone(hz, first_v, 1.5);
            let st = Station::new(station(s));
            let mut e = engine_on(s, LadderMode::Manual, law(), &st, |_| {});
            let err = play_until_refused(&mut e);
            eprintln!(
                "{} {hz} Hz: {err}\n{}\n{}",
                s.name(),
                plays_line(&e),
                readings_of(&e)
            );
            assert_eq!(err.reason(), "unseen_drive", "{} {hz} Hz: {err}", s.name());
            assert!(err.to_string().contains("outside the band"), "{err}");
            assert_eq!(e.state(), (RunState::Held, Phase::UnseenDriveHold));
            let hold = e.unseen_hold().cloned().expect("the hold");
            assert!(hold.trip.value >= hold.trip.bound, "{hold:?}");
            played_within_the_stops(&e);
            let sent = starts(&st);
            assert_eq!(e.play().unwrap_err().reason(), "wrong_state");
            assert_eq!(starts(&st), sent);

            let st = Station::new(station(s));
            let mut e = engine_on(s, LadderMode::Auto, law(), &st, |_| {});
            let end = e.run_to_end().unwrap();
            eprintln!(
                "{} {hz} Hz: {:?} {}: {}",
                s.name(),
                end.outcome,
                end.reason,
                end.detail
            );
            assert_eq!(end.outcome, Outcome::SafeStop, "{}", end.detail);
            assert_eq!(
                end.reason,
                "unseen_drive",
                "{} {hz} Hz: {}",
                s.name(),
                end.detail
            );
            played_within_the_stops(&e);
            assert_eq!(starts(&st), played_before_runs(&e) + e.reports().len());
        }
    }
}

/// How far a test's stops sit above the drive the rest taper alone puts
/// outside the band: the engine tapers every drive's ends to rest on a raised
/// cosine, which spreads a little of a drive that is in the band outside it.
/// The guard counts that drive, as it should; these tests set their stops
/// this factor above the largest leak measured on their own runs.
const TAPER_LEAK_MARGIN: f64 = 2.0;

/// The largest share and peak (percent, of the drive's energy and of a
/// ceiling) the rest taper put outside the band on any play of `matrix` on
/// the square 4 x 4 and the tall 6 x 3, the runs of [`inert_on`]. Measured
/// on 2026-12-02: 3.568e-4 % and 1.430e-2 % on the 4 x 4, 1.764e-3 % and
/// 2.574e-2 % on the 6 x 3.
const MATRIX_TAPER_LEAK_PCT: (f64, f64) = (1.764e-3, 2.574e-2);

/// The same for the in-band tone of
/// [`mimo_twr_the_unseen_drive_judges_drive_outside_the_band_on_every_setup_and_in_band_only_when_wide`]
/// (a 20 mV tone at 300 Hz over the whole record, the quiet margins
/// included, so more of it lies under the taper): at most 2.294e-4 % and
/// 2.835e-2 % on the 4 x 4, 1.465e-3 % and 2.542e-1 % on the 6 x 3, the peak
/// growing with the rung. The 2 mV offset of the same test reads 6.229e-3 %
/// and 5.706e-2 % on its first play on the 4 x 4, 1.430e-2 % and 6.971e-2 %
/// on the 6 x 3: over the share stop by 2.1 and 4.9 times, under the
/// peak stop, so the share stop is the one it meets.
const TONE_TAPER_LEAK_PCT: (f64, f64) = (1.465e-3, 2.542e-1);

/// Every unseen-drive alarm and stop at [`TAPER_LEAK_MARGIN`] times `leak`
/// (share, peak).
fn stops_over(leak: (f64, f64)) -> impl Fn(&mut MimoTwrConfig) + Copy {
    move |c: &mut MimoTwrConfig| {
        c.limits.unseen_share_alarm_pct = Some(TAPER_LEAK_MARGIN * leak.0);
        c.limits.unseen_share_stop_pct = Some(TAPER_LEAK_MARGIN * leak.0);
        c.limits.unseen_peak_alarm_pct = Some(TAPER_LEAK_MARGIN * leak.1);
        c.limits.unseen_peak_stop_pct = Some(TAPER_LEAK_MARGIN * leak.1);
    }
}

/// What the guard judges on each kind of setup. On a square or tall setup
/// it judges drive outside the band: a 2 mV steady offset on the first drive
/// is stopped before the first play is sent, at stops twice the largest
/// share and peak the rest taper alone put outside the band on these runs
/// ([`TONE_TAPER_LEAK_PCT`]). In band it judges nothing there: an in-band
/// tone added to the drive, at the same stops, reads no more than the
/// taper's own leak and neither alarms nor stops, and the run plays; each
/// of its readings is the drive outside the band computed here on the drive
/// as played ([`outside_band`]). With more drives than controls it judges
/// in band as well.
#[test]
fn mimo_twr_the_unseen_drive_judges_drive_outside_the_band_on_every_setup_and_in_band_only_when_wide(
) {
    let tight = stops_over(TONE_TAPER_LEAK_PCT);
    let (share_stop, peak_stop) = (
        TAPER_LEAK_MARGIN * TONE_TAPER_LEAK_PCT.0,
        TAPER_LEAK_MARGIN * TONE_TAPER_LEAK_PCT.1,
    );
    for s in NOT_WIDE {
        // Outside the band: judged.
        let st = Station::new(station(s));
        let mut e = engine_on(s, LadderMode::Auto, tone(0.0, 0.002, 1.0), &st, tight);
        assert!(!e.judges_in_band(), "{}", s.name());
        let before = starts(&st);
        let end = e.run_to_end().unwrap();
        eprintln!("{} offset: {:?}: {}", s.name(), end.outcome, end.detail);
        assert_eq!(
            end.outcome,
            Outcome::SafeStop,
            "{}: {}",
            s.name(),
            end.detail
        );
        assert_eq!(end.reason, "unseen_drive", "{}: {}", s.name(), end.detail);
        assert!(e.reports().is_empty(), "{}: {}", s.name(), plays_line(&e));
        assert_eq!(
            starts(&st),
            before,
            "{}: the refused play was sent",
            s.name()
        );

        // In the band: not judged.
        let st = Station::new(station(s));
        let mut e = engine_on(s, LadderMode::Auto, tone(300.0, 0.02, 1.0), &st, tight);
        let (end, played) = run_keeping_drives(&mut e);
        eprintln!(
            "{} in band: {:?}: {}\n{}\n{}",
            s.name(),
            end.outcome,
            end.detail,
            plays_line(&e),
            readings_of(&e)
        );
        assert_ne!(end.reason, "unseen_drive", "{}: {}", s.name(), end.detail);
        assert!(!e.reports().is_empty(), "{}: nothing played", s.name());
        assert_eq!(played.len(), e.reports().len());
        let setup = e.setup().expect("identified").clone();
        for (p, (index, drive)) in e.reports().iter().zip(&played) {
            let u = p.unseen_drive.as_ref().expect("read on every setup");
            // The reading is the drive outside the band as played,
            // computed here, so it is under the stops because the drive
            // is, not because the guard read less.
            assert_eq!(p.play_index, *index);
            let (share, peak) = outside_band(
                drive,
                setup.record_len,
                setup.fs_hz,
                (setup.band_lo_hz, setup.band_hi_hz),
                &setup.drive_ceiling_v,
            );
            assert!(
                within(u.share_pct, share, LEAK_READING_TOL)
                    && within(u.worst_peak().0, peak, LEAK_READING_TOL),
                "{}: #{} read {u:?}, computed {share:.6e} % and {peak:.6e} %",
                s.name(),
                p.play_index
            );
            assert!(
                u.share_pct < share_stop && u.worst_peak().0 < peak_stop,
                "{}: #{} {u:?}",
                s.name(),
                p.play_index
            );
            assert!(
                p.alarms
                    .iter()
                    .chain(p.trip.iter())
                    .all(|t| !matches!(t.kind, TripKind::UnseenShare | TripKind::UnseenPeak)),
                "{}: #{}: {:?} {:?}",
                s.name(),
                p.play_index,
                p.trip,
                p.alarms
            );
        }
    }
    let st = Station::new(station(WIDE));
    assert!(engine(wide_config(LadderMode::Auto), builtin("matrix"), &st).judges_in_band());
}

/// The run to its end as [`MimoTwrEngine::run_to_end`] plays it, every
/// play's record taken as it is made (the engine holds one): the run's end
/// and each play's drives as played, by play index.
fn run_keeping_drives(
    e: &mut MimoTwrEngine,
) -> (hertzforge_mimo_twr::RunEnd, Vec<(u64, Vec<f64>)>) {
    let mut played = Vec::new();
    while e.state().0 != RunState::Finished {
        match e.state().1 {
            Phase::Holding => e.advance().unwrap(),
            _ => {
                if let Err(err) = e.play() {
                    assert_eq!(e.state().0, RunState::Finished, "{err}");
                }
            }
        }
        for rec in e.take_play_records() {
            played.push((rec.play_index, rec.drives));
        }
    }
    (e.end().cloned().expect("finished"), played)
}

/// The drive outside `band` (DC included) of `drive` (`nd` drives of `n`
/// frames, as played), computed here from its spectrum: its share of the
/// drive's energy, percent, and its largest peak on any drive against that
/// drive's ceiling in `ceilings_v`, percent. What the guard reads on a
/// square or tall setup, made apart from it.
fn outside_band(
    drive: &[f64],
    n: usize,
    fs: f64,
    band: (f64, f64),
    ceilings_v: &[f64],
) -> (f64, f64) {
    let nd = ceilings_v.len();
    use hertzforge_mimo_twr::law_math::spectrum::{channels_irfft, channels_rfft};
    let lines = n / 2 + 1;
    let mut spec = channels_rfft(drive, nd, n).unwrap();
    let df = fs / n as f64;
    for d in 0..nd {
        for k in 1..lines {
            let f = k as f64 * df;
            if f >= band.0 && f <= band.1 {
                spec[d * lines + k] = hertzforge_sdm::C64::new(0.0, 0.0);
            }
        }
    }
    let out = channels_irfft(&spec, nd, n).unwrap();
    let energy = |x: &[f64]| x.iter().map(|v| v * v).sum::<f64>();
    let peak = out
        .chunks(n)
        .zip(ceilings_v)
        .map(|(x, c)| 100.0 * x.iter().fold(0.0f64, |m, v| m.max(v.abs())) / c)
        .fold(0.0f64, f64::max);
    (100.0 * energy(&out) / energy(drive), peak)
}

/// `a` within `tol` (a fraction) of `b`.
fn within(a: f64, b: f64, tol: f64) -> bool {
    (a - b).abs() <= tol * b.abs()
}

/// Every play of `matrix` on `s`, at stops twice the largest the rest taper
/// alone put outside the band on these runs ([`MATRIX_TAPER_LEAK_PCT`]), far
/// under anything the wide setup's laws read: on a square or tall setup
/// `matrix` puts no drive outside the band of its own, so the readings are
/// the taper's and the guard never stops the run. Each play's reading is
/// the taper's leak computed here on the drive as played
/// ([`outside_band`]), within [`LEAK_READING_TOL`], so a guard that read
/// less than the drive carries fails here and not only at a stop.
fn inert_on(s: TwrStructure) {
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    stops_over(MATRIX_TAPER_LEAK_PCT)(&mut cfg);
    let st = Station::new(station(s));
    let mut e = MimoTwrEngine::new(cfg, Arc::new(r), builtin("matrix"), whole).unwrap();
    e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
        .unwrap();
    e.identify().unwrap();
    widen_held(&mut e);
    let (end, played) = run_keeping_drives(&mut e);
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    assert_ne!(end.reason, "unseen_drive", "{}", end.detail);
    assert!(!e.reports().is_empty());
    assert_eq!(played.len(), e.reports().len());
    let setup = e.setup().expect("identified").clone();
    let band = (setup.band_lo_hz, setup.band_hi_hz);
    let mut top = (0.0f64, 0.0f64);
    for (p, (index, drive)) in e.reports().iter().zip(&played) {
        let u = p.unseen_drive.as_ref().expect("read on every setup");
        assert_eq!(p.play_index, *index);
        let (share, peak) = outside_band(
            drive,
            setup.record_len,
            setup.fs_hz,
            band,
            &setup.drive_ceiling_v,
        );
        assert!(
            within(u.share_pct, share, LEAK_READING_TOL)
                && within(u.worst_peak().0, peak, LEAK_READING_TOL),
            "#{}: read {:.6e} % and {:.6e} %, computed {share:.6e} % and {peak:.6e} %",
            p.play_index,
            u.share_pct,
            u.worst_peak().0
        );
        top = (top.0.max(u.share_pct), top.1.max(u.worst_peak().0));
        assert!(
            p.alarms
                .iter()
                .chain(p.trip.iter())
                .all(|t| !matches!(t.kind, TripKind::UnseenShare | TripKind::UnseenPeak)),
            "#{}: {:?} {:?}",
            p.play_index,
            p.trip,
            p.alarms
        );
    }
    eprintln!(
        "{}: largest share {:.3e} %, peak {:.3e} %",
        s.name(),
        top.0,
        top.1
    );
    let bound = (
        TAPER_LEAK_MARGIN * MATRIX_TAPER_LEAK_PCT.0,
        TAPER_LEAK_MARGIN * MATRIX_TAPER_LEAK_PCT.1,
    );
    assert!(top.0 < bound.0 && top.1 < bound.1, "{top:?} {bound:?}");
}

#[test]
fn mimo_twr_square_and_tall_setups_read_no_unseen_drive_and_never_trip() {
    inert_on(TwrStructure::Linear4x4);
    inert_on(TwrStructure::Tall6x3);
}

/// How close the guard's reading of the taper's leak must be to the leak
/// computed on the drive as played ([`outside_band`]), as a fraction of it.
const LEAK_READING_TOL: f64 = 1e-6;

/// How close the guard's reading of a known tone must be to the value
/// computed from the tone's amplitude, as a fraction of it.
const TONE_READING_TOL: f64 = 0.02;

/// The tone's amplitude on the first drive at full level, volts.
const KNOWN_TONE_V: f64 = 0.05;

/// The part of `drive` (as played) in the band that the controls do not
/// see on a setup with more drives than controls, computed here on the
/// identified model, `(I - H^+ H) D` on each record line's nearest grid
/// line, as a time record per drive; zero on a square or tall setup, where
/// nothing in band is judged.
fn unseen_in_band(drive: &[f64], setup: &hertzforge_mimo_twr::Setup) -> Vec<f64> {
    use hertzforge_mimo_twr::law_math::spectrum::{channels_irfft, channels_rfft};
    use hertzforge_sdm::C64;
    let (nd, n) = (setup.drives, setup.record_len);
    if nd <= setup.controls {
        return vec![0.0; drive.len()];
    }
    let p = hertzforge_mimo_twr::judge::projection(&setup.model).expect("a split");
    let lines = n / 2 + 1;
    let spec = channels_rfft(drive, nd, n).unwrap();
    let mut out = vec![C64::new(0.0, 0.0); spec.len()];
    let df = setup.fs_hz / n as f64;
    for k in 1..lines {
        let f = k as f64 * df;
        if f < setup.band_lo_hz || f > setup.band_hi_hz {
            continue;
        }
        let g = ((f / setup.model.grid_df_hz).round() as usize).min(p.lines() - 1);
        for i in 0..nd {
            let seen = (0..nd)
                .map(|j| p.get(g, i, j) * spec[j * lines + k])
                .fold(C64::new(0.0, 0.0), |a, b| a + b);
            out[i * lines + k] = spec[i * lines + k] - seen;
        }
    }
    channels_irfft(&out, nd, n).unwrap()
}

/// The guard's reading pinned to a known drive. `matrix`'s answer, set to
/// the band, with a tone of [`KNOWN_TONE_V`] at 200 Hz over the band added
/// on the first drive every call ([`known_tone`]), is played on a square, a
/// tall and a wide setup. Its share and peak are computed here: the tone
/// from its amplitude alone, with the rest taper and the rung applied, and
/// on the wide setup with the in-band part the controls do not see
/// ([`unseen_in_band`]); their energy over the played drive's, and the
/// largest sample on any drive against its ceiling of 1 V. On every play
/// the guard's reading and the alarms it raises (set low, so every play
/// raises both) are within [`TONE_READING_TOL`] of those values. A guard
/// that read a tenth less than the drive carries, or judged a tenth less
/// than it read, fails here. What is left between the two is the drive the
/// taper spreads across the band's edges (measured at most 0.02 % of the
/// share and 1.4 % of the peak).
#[test]
fn mimo_twr_the_unseen_drive_guard_reads_a_known_tone_outside_the_band_at_its_computed_share_and_peak(
) {
    for s in [TwrStructure::Linear4x4, TwrStructure::Tall6x3, WIDE] {
        let hz = s.band_hz().1 + 200.0;
        let st = Station::new(station(s));
        let low = |c: &mut MimoTwrConfig| {
            c.limits.unseen_share_alarm_pct = Some(1e-6);
            c.limits.unseen_peak_alarm_pct = Some(1e-6);
        };
        let mut e = engine_on(s, LadderMode::Auto, known_tone(hz, KNOWN_TONE_V), &st, low);
        let (end, played) = run_keeping_drives(&mut e);
        eprintln!("{}: {:?}: {}", s.name(), end.outcome, end.detail);
        assert_ne!(end.reason, "unseen_drive", "{}: {}", s.name(), end.detail);
        assert!(!e.reports().is_empty(), "{}: nothing played", s.name());
        assert_eq!(played.len(), e.reports().len());
        let setup = e.setup().expect("identified").clone();
        let n = setup.record_len;
        let taper = RestTaper::new(n, setup.section_start, setup.section_len).unwrap();
        let df = setup.fs_hz / n as f64;
        let w = std::f64::consts::TAU * (hz / df).round() * df / setup.fs_hz;
        let shape: Vec<f64> = (0..n)
            .map(|t| taper.weight(t) * (w * t as f64).cos())
            .collect();
        let shape_energy = shape.iter().map(|v| v * v).sum::<f64>();
        let (mut worst_share, mut worst_peak) = (0.0f64, 0.0f64);
        for (p, (index, drive)) in e.reports().iter().zip(&played) {
            assert_eq!(p.play_index, *index);
            let what = format!("{} #{}", s.name(), p.play_index);
            let amp = KNOWN_TONE_V * 10f64.powf(p.rung_db / 20.0);
            // The tone as played, fitted on the first drive: the known
            // amplitude.
            let fitted = drive[..n]
                .iter()
                .zip(&shape)
                .map(|(x, s)| x * s)
                .sum::<f64>()
                / shape_energy;
            assert!(
                within(fitted, amp, 1e-3),
                "{what}: tone {fitted} V, known {amp} V"
            );
            let mut unseen = unseen_in_band(drive, &setup);
            for (u, s) in unseen.iter_mut().zip(&shape) {
                *u += amp * s;
            }
            let energy = |x: &[f64]| x.iter().map(|v| v * v).sum::<f64>();
            let share = 100.0 * energy(&unseen) / energy(drive);
            let peak = unseen
                .chunks(n)
                .zip(&setup.drive_ceiling_v)
                .map(|(x, c)| 100.0 * x.iter().fold(0.0f64, |m, v| m.max(v.abs())) / c)
                .fold(0.0f64, f64::max);
            let u = p.unseen_drive.as_ref().expect("read on every setup");
            let alarm = |k: TripKind| {
                p.alarms
                    .iter()
                    .find(|t| t.kind == k)
                    .map_or(f64::NAN, |t| t.value)
            };
            let (a_share, a_peak) = (alarm(TripKind::UnseenShare), alarm(TripKind::UnseenPeak));
            let off = |a: f64, b: f64| 100.0 * (a / b - 1.0);
            eprintln!(
                "{what} {} dB: share read {:.6e} %, alarm {a_share:.6e} %, computed {share:.6e} % \
                 ({:+.4} %); peak read {:.6e} %, alarm {a_peak:.6e} %, computed {peak:.6e} % \
                 ({:+.4} %)",
                p.rung_db,
                u.share_pct,
                off(u.share_pct, share),
                u.worst_peak().0,
                off(u.worst_peak().0, peak),
            );
            worst_share = worst_share.max(off(u.share_pct, share).abs());
            worst_peak = worst_peak.max(off(u.worst_peak().0, peak).abs());
            assert!(
                within(u.share_pct, share, TONE_READING_TOL),
                "{what}: {u:?}, {share}"
            );
            assert!(
                within(u.worst_peak().0, peak, TONE_READING_TOL),
                "{what}: {u:?}, {peak}"
            );
            assert!(
                within(a_share, share, TONE_READING_TOL),
                "{what}: {:?}",
                p.alarms
            );
            assert!(
                within(a_peak, peak, TONE_READING_TOL),
                "{what}: {:?}",
                p.alarms
            );
        }
        eprintln!(
            "{}: the reading at most {worst_share:.4} % (share) and {worst_peak:.4} % (peak) off \
             the computed value",
            s.name()
        );
    }
}

/// The tone probe on the manual ladder, held a few plays in: the hold, with
/// a drive played to go back to and a rung below.
fn held_after_a_play(st: &Station) -> MimoTwrEngine {
    let mut e = engine(wide_config(LadderMode::Manual), probed(TONE), st);
    let err = play_until_refused(&mut e);
    assert_eq!(err.reason(), "unseen_drive", "{err}\n{}", plays_line(&e));
    e
}

#[test]
fn mimo_twr_the_unseen_drive_hold_replays_the_last_drive_goes_down_a_rung_or_ends() {
    let rungs = wide_config(LadderMode::Manual).ladder.rungs_db;
    // Replay: the last drive played is played again at the level it was
    // played at. Here the refused play was the first at a new rung, so the
    // run goes back to the rung below it.
    let st = Station::new(station(WIDE));
    let mut e = held_after_a_play(&st);
    let hold = e.unseen_hold().cloned().unwrap();
    eprintln!("{hold:?}\n{}", plays_line(&e));
    assert_eq!(
        hold.choices,
        vec![
            UnseenHoldChoice::ReplayLast,
            UnseenHoldChoice::RungDown,
            UnseenHoldChoice::End
        ]
    );
    let (held_at, sent) = (e.next_rung_db(), starts(&st));
    let played_at = e.reports().last().unwrap().rung_db;
    assert!(played_at < held_at, "{played_at} {held_at}");
    let last = st.log.lock().unwrap().peak_written[sent - 1];
    e.resolve_unseen_hold(UnseenHoldChoice::ReplayLast).unwrap();
    assert_eq!(e.state(), (RunState::Running, Phase::Iterating));
    assert_eq!(e.unseen_hold(), None);
    assert_eq!(e.next_rung_db(), played_at);
    let again = e.play().unwrap().clone();
    assert_eq!((again.rung_db, again.plays_at_rung), (played_at, 1));
    assert!(again.limited);
    assert_eq!(starts(&st), sent + 1);
    // The same drive at the same level: the same peak written.
    let now = st.log.lock().unwrap().peak_written[sent];
    assert!(
        ((now / last) as f64 - 1.0).abs() < 1e-6,
        "{last} then {now} V"
    );
    // The answer is kept with the hold.
    assert_eq!(
        e.record().unseen_holds.last().and_then(|h| h.answer),
        Some(UnseenHoldChoice::ReplayLast)
    );

    // Replay where the refused play was at the rung the last drive was
    // played at: the run stays at that rung, in the phase it held from.
    let st = Station::new(station(WIDE));
    let mut e = engine(wide_config(LadderMode::Manual), probed(TONE), &st);
    let err = loop {
        if let Err(err) = e.play() {
            break err;
        }
        assert!(e.reports().len() < 60, "never refused:\n{}", plays_line(&e));
    };
    assert_eq!(err.reason(), "unseen_drive", "{err}\n{}", plays_line(&e));
    let played_at = e.reports().last().unwrap().rung_db;
    assert_eq!(e.next_rung_db(), played_at);
    let hold = e.unseen_hold().cloned().unwrap();
    // At the first rung there is no rung below.
    assert_eq!(played_at, rungs[0]);
    assert_eq!(
        hold.choices,
        vec![UnseenHoldChoice::ReplayLast, UnseenHoldChoice::End]
    );
    let before = e.reports().last().unwrap().plays_at_rung;
    let sent = starts(&st);
    let last = st.log.lock().unwrap().peak_written[sent - 1];
    e.resolve_unseen_hold(UnseenHoldChoice::ReplayLast).unwrap();
    assert_eq!(e.state().0, RunState::Running);
    let again = e.play().unwrap().clone();
    assert_eq!(
        (again.rung_db, again.plays_at_rung),
        (played_at, before + 1)
    );
    let now = st.log.lock().unwrap().peak_written[sent];
    assert!(
        ((now / last) as f64 - 1.0).abs() < 1e-6,
        "{last} then {now} V"
    );

    // Down a rung: one rung below the level the last drive was played at,
    // afresh, with that drive.
    let st = Station::new(station(WIDE));
    let mut e = held_after_a_play(&st);
    let played_at = e.reports().last().unwrap().rung_db;
    let i = rungs.iter().position(|r| *r == played_at).unwrap();
    let sent = starts(&st);
    let last = st.log.lock().unwrap().peak_written[sent - 1];
    e.resolve_unseen_hold(UnseenHoldChoice::RungDown).unwrap();
    assert_eq!(e.state(), (RunState::Running, Phase::Iterating));
    assert_eq!(e.next_rung_db(), rungs[i - 1]);
    let down = e.play().unwrap().clone();
    assert_eq!((down.rung_db, down.plays_at_rung), (rungs[i - 1], 1));
    assert_eq!(starts(&st), sent + 1);
    let now = st.log.lock().unwrap().peak_written[sent];
    let step = 10f64.powf((rungs[i - 1] - played_at) / 20.0);
    assert!(
        ((now / last) as f64 / step - 1.0).abs() < 1e-6,
        "{last} then {now} V, {step}"
    );

    // End: safe, nothing more sent.
    let st = Station::new(station(WIDE));
    let mut e = held_after_a_play(&st);
    let sent = starts(&st);
    e.resolve_unseen_hold(UnseenHoldChoice::End).unwrap();
    assert_eq!(e.state().0, RunState::Finished);
    let end = e.end().cloned().unwrap();
    assert_eq!(
        (end.outcome, end.reason.as_str()),
        (Outcome::SafeStop, "unseen_drive")
    );
    assert_eq!(starts(&st), sent);
}

#[test]
fn mimo_twr_no_answer_to_the_unseen_drive_hold_raises_the_level() {
    // The operator goes down a rung after a drive played above the first;
    // the next play is refused. Replay plays the last drive at the rung in
    // force, not back up at the rung it was played at, and down one rung is
    // one below the rung in force.
    let rungs = wide_config(LadderMode::Manual).ladder.rungs_db;
    let held_after_going_down = |st: &Station| {
        let mut e = engine(wide_config(LadderMode::Manual), probed(TONE), st);
        // Three plays of the tone go out under the stops (the fourth reads
        // over the share stop at any level).
        while e.reports().len() < 3 {
            if e.state().1 == Phase::Holding {
                e.advance().unwrap();
            }
            e.play().unwrap();
        }
        let played_at = e.reports().last().unwrap().rung_db;
        let i = rungs.iter().position(|r| *r == played_at).unwrap();
        assert!(i >= 2, "played at {played_at} dB\n{}", plays_line(&e));
        e.rung_down().unwrap();
        assert_eq!(e.next_rung_db(), rungs[i - 1]);
        let err = e.play().unwrap_err();
        assert_eq!(err.reason(), "unseen_drive", "{err}\n{}", plays_line(&e));
        (e, i)
    };

    let st = Station::new(station(WIDE));
    let (mut e, i) = held_after_going_down(&st);
    let hold = e.unseen_hold().cloned().unwrap();
    eprintln!("{hold:?}\n{}", plays_line(&e));
    assert_eq!(hold.rung_db, rungs[i - 1]);
    assert_eq!(
        hold.choices,
        vec![
            UnseenHoldChoice::ReplayLast,
            UnseenHoldChoice::RungDown,
            UnseenHoldChoice::End
        ]
    );
    let sent = starts(&st);
    let last = st.log.lock().unwrap().peak_written[sent - 1];
    e.resolve_unseen_hold(UnseenHoldChoice::ReplayLast).unwrap();
    assert_eq!(e.state(), (RunState::Running, Phase::Iterating));
    assert_eq!(e.next_rung_db(), rungs[i - 1]);
    let again = e.play().unwrap().clone();
    assert_eq!(again.rung_db, rungs[i - 1]);
    assert!(again.limited);
    assert_eq!(starts(&st), sent + 1);
    // The same drive one rung lower than it was played: one rung's step
    // down in the peak written.
    let now = st.log.lock().unwrap().peak_written[sent];
    let step = 10f64.powf((rungs[i - 1] - rungs[i]) / 20.0);
    assert!(
        ((now / last) as f64 / step - 1.0).abs() < 1e-6,
        "{last} then {now} V, {step}"
    );

    // Down one rung: one below the rung in force.
    let st = Station::new(station(WIDE));
    let (mut e, i) = held_after_going_down(&st);
    let sent = starts(&st);
    let last = st.log.lock().unwrap().peak_written[sent - 1];
    e.resolve_unseen_hold(UnseenHoldChoice::RungDown).unwrap();
    assert_eq!(e.next_rung_db(), rungs[i - 2]);
    let down = e.play().unwrap().clone();
    assert_eq!((down.rung_db, down.plays_at_rung), (rungs[i - 2], 1));
    let now = st.log.lock().unwrap().peak_written[sent];
    let step = 10f64.powf((rungs[i - 2] - rungs[i]) / 20.0);
    assert!(
        ((now / last) as f64 / step - 1.0).abs() < 1e-6,
        "{last} then {now} V, {step}"
    );
}

#[test]
fn mimo_twr_a_choice_the_unseen_drive_hold_does_not_offer_is_refused_and_changes_nothing() {
    // The seed itself refused: there is no played drive to go back to, so
    // the hold offers the end alone.
    let st = Station::new(station(WIDE));
    let probe = UnseenProbe {
        first_v: 0.15,
        ..TONE
    };
    let mut e = engine(wide_config(LadderMode::Manual), probed(probe), &st);
    let err = e.play().unwrap_err();
    assert_eq!(err.reason(), "unseen_drive", "{err}");
    let hold = e.unseen_hold().cloned().unwrap();
    assert_eq!(hold.choices, vec![UnseenHoldChoice::End]);
    let before = (
        e.state(),
        e.next_rung_db(),
        e.prediction().cloned(),
        e.reports().len(),
        starts(&st),
    );
    let record = serde_json::to_value(e.record()).unwrap();
    for c in [UnseenHoldChoice::ReplayLast, UnseenHoldChoice::RungDown] {
        let why = e.resolve_unseen_hold(c).unwrap_err().to_string();
        eprintln!("{why}");
        assert!(why.contains("not offered"), "{why}");
        assert_eq!(
            (
                e.state(),
                e.next_rung_db(),
                e.prediction().cloned(),
                e.reports().len(),
                starts(&st),
            ),
            before
        );
        assert_eq!(e.unseen_hold(), Some(&hold));
        assert_eq!(serde_json::to_value(e.record()).unwrap(), record);
    }
    // An answer when no such hold is in force is refused too.
    e.resolve_unseen_hold(UnseenHoldChoice::End).unwrap();
    assert_eq!(
        e.resolve_unseen_hold(UnseenHoldChoice::End)
            .unwrap_err()
            .reason(),
        "wrong_state"
    );
    assert_eq!(starts(&st), before.4);
}
