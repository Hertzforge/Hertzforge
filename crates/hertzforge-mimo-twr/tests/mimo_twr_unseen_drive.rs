//! The unseen drive's guard: drive the controls do not see, on a setup with
//! more drives than controls, read before every play and stopped before it
//! is sent. A probe adds such drive to `matrix`'s, growing every play: as one
//! tone it is stopped by its share of the drive's energy, as a narrow band by
//! its peak. Square and tall setups are read but never judged.

mod common;

use common::station::Station;
use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    ChannelRole, EngineError, LadderMode, MimoTwrConfig, MimoTwrEngine, MimoTwrLawFactory, Outcome,
    Phase, RunState, TripKind, UnseenHoldChoice,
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

/// `matrix`'s drive with a steady offset on the first drive: drive outside
/// the band, which counts as unseen on any setup.
struct OffsetFactory(Arc<dyn MimoTwrLawFactory>);
struct OffsetLaw(Box<dyn hertzforge_mimo_twr::MimoTwrLaw + Send>, usize);

impl MimoTwrLawFactory for OffsetFactory {
    fn build(
        &self,
        setup: &hertzforge_mimo_twr::Setup,
    ) -> Result<Box<dyn hertzforge_mimo_twr::MimoTwrLaw + Send>, hertzforge_mimo_twr::LawFault>
    {
        Ok(Box::new(OffsetLaw(self.0.build(setup)?, setup.drives)))
    }
    fn describe(&self) -> hertzforge_mimo_twr::LawDescriptor {
        self.0.describe()
    }
    fn manifest(&self) -> hertzforge_mimo_twr::LawManifest {
        self.0.manifest()
    }
    fn kind(&self) -> hertzforge_mimo_twr::LawKind {
        self.0.kind()
    }
}

impl OffsetLaw {
    /// The first drive's span of the call's drive: drives are laid out one
    /// after another.
    fn offset(&self, out: &mut hertzforge_mimo_twr::PlayOutputs) {
        let n = out.drive.len() / self.1;
        for x in out.drive.iter_mut().take(n) {
            *x += 0.002;
        }
    }
}

impl hertzforge_mimo_twr::MimoTwrLaw for OffsetLaw {
    fn name(&self) -> &str {
        self.0.name()
    }
    fn seed(
        &mut self,
        inputs: &hertzforge_mimo_twr::PlayInputs<'_>,
        out: &mut hertzforge_mimo_twr::PlayOutputs,
    ) -> Result<(), hertzforge_mimo_twr::LawFault> {
        self.0.seed(inputs, out)?;
        self.offset(out);
        Ok(())
    }
    fn iterate(
        &mut self,
        inputs: &hertzforge_mimo_twr::PlayInputs<'_>,
        out: &mut hertzforge_mimo_twr::PlayOutputs,
    ) -> Result<(), hertzforge_mimo_twr::LawFault> {
        self.0.iterate(inputs, out)?;
        self.offset(out);
        Ok(())
    }
}

/// On a square or tall setup the readings are taken but not judged: a
/// drive with an offset (drive outside the band, so unseen on any setup)
/// reads over every limit and neither alarms nor stops.
#[test]
fn mimo_twr_the_unseen_drive_is_judged_only_with_more_drives_than_controls() {
    for s in [TwrStructure::Linear4x4, TwrStructure::Tall6x3] {
        let r = reference(s, SECTION, 11);
        let mut cfg = config(s, &r, "matrix");
        cfg.limits.unseen_share_alarm_pct = Some(1e-6);
        cfg.limits.unseen_share_stop_pct = Some(1e-6);
        cfg.limits.unseen_peak_alarm_pct = Some(1e-6);
        cfg.limits.unseen_peak_stop_pct = Some(1e-6);
        let st = Station::new(station(s));
        let law: Arc<dyn MimoTwrLawFactory> = Arc::new(OffsetFactory(builtin("matrix")));
        let mut e = MimoTwrEngine::new(cfg, Arc::new(r), law, whole).unwrap();
        e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
            .unwrap();
        e.identify().unwrap();
        widen_held(&mut e);
        let end = e.run_to_end().unwrap();
        eprintln!(
            "{}: {:?}: {}\n{}",
            s.name(),
            end.outcome,
            end.detail,
            plays_line(&e)
        );
        assert_ne!(end.reason, "unseen_drive", "{}: {}", s.name(), end.detail);
        assert!(!e.reports().is_empty(), "{}: nothing played", s.name());
        for p in e.reports() {
            let u = p.unseen_drive.as_ref().expect("read on every setup");
            assert!(
                u.share_pct > 1e-6 && u.worst_peak().0 > 1e-6,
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
}

/// Every play of `matrix` on `s`, at stops far under anything the wide
/// setup's laws read: on a square or tall setup the readings are nothing and
/// the guard never stops the run.
fn inert_on(s: TwrStructure) {
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.limits.unseen_share_alarm_pct = Some(1e-6);
    cfg.limits.unseen_share_stop_pct = Some(1e-6);
    cfg.limits.unseen_peak_alarm_pct = Some(1e-6);
    cfg.limits.unseen_peak_stop_pct = Some(1e-6);
    let st = Station::new(station(s));
    let mut e = MimoTwrEngine::new(cfg, Arc::new(r), builtin("matrix"), whole).unwrap();
    e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
        .unwrap();
    e.identify().unwrap();
    widen_held(&mut e);
    let end = e.run_to_end().unwrap();
    eprintln!("{:?}: {}\n{}", end.outcome, end.detail, plays_line(&e));
    assert_ne!(end.reason, "unseen_drive", "{}", end.detail);
    assert!(!e.reports().is_empty());
    let mut top = (0.0f64, 0.0f64);
    for p in e.reports() {
        let u = p.unseen_drive.as_ref().expect("read on every setup");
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
    assert!(top.0 < 1e-6 && top.1 < 1e-6, "{top:?}");
}

#[test]
fn mimo_twr_square_and_tall_setups_read_no_unseen_drive_and_never_trip() {
    inert_on(TwrStructure::Linear4x4);
    inert_on(TwrStructure::Tall6x3);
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
