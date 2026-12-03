//! The drive's ends at rest: the engine tapers every drive a law answers to
//! 0 V at both ends before its guards judge it, so the drive played, the
//! drive recorded and the drive handed back to the law are one drive, at
//! rest at both ends, whatever the law answered; a drive replayed or scaled
//! to another rung is that drive again, not tapered a second time.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrConfig, MimoTwrEngine, MimoTwrLaw,
    MimoTwrLawFactory, Outcome, PlayInputs, PlayKind, PlayOutputs, Repeats, RestTaper, Setup,
};
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_module_abi::StationClass;
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// One iterate call as [`Watched`] saw it: the play it followed, the drive
/// in force it was given, and the drive it answered.
#[derive(Clone)]
struct Seen {
    after_play: u64,
    drive_in_force: Vec<f64>,
    answer: Vec<f64>,
}

/// A law that is one law for its seed and another for every later call,
/// keeping what each iterate was given and answered.
struct Watched {
    seed: Arc<dyn MimoTwrLawFactory>,
    rest: Arc<dyn MimoTwrLawFactory>,
    seen: Arc<Mutex<Vec<Seen>>>,
}

struct WatchedLaw {
    seed: Box<dyn MimoTwrLaw + Send>,
    rest: Box<dyn MimoTwrLaw + Send>,
    seen: Arc<Mutex<Vec<Seen>>>,
}

impl MimoTwrLaw for WatchedLaw {
    fn name(&self) -> &str {
        self.rest.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.seed.seed(inputs, out)
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.rest.iterate(inputs, out)?;
        self.seen.lock().unwrap().push(Seen {
            after_play: inputs.play_index,
            drive_in_force: inputs.drive_in_force.to_vec(),
            answer: out.drive.clone(),
        });
        Ok(())
    }
}

impl MimoTwrLawFactory for Watched {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(WatchedLaw {
            seed: self.seed.build(setup)?,
            rest: self.rest.build(setup)?,
            seen: self.seen.clone(),
        }))
    }
    fn describe(&self) -> LawDescriptor {
        self.rest.describe()
    }
    fn manifest(&self) -> LawManifest {
        let mut m = self.rest.manifest();
        for v in self.seed.manifest().values {
            if !m.values.contains(&v) {
                m.values.push(v);
            }
        }
        m
    }
    fn kind(&self) -> LawKind {
        self.rest.kind()
    }
}

/// The misbehaving law file in `mode`.
fn misbehave(mode: &str) -> Arc<dyn MimoTwrLawFactory> {
    let law = law_host()
        .load_twr_mimo(&law_file("law_fixture_twr_mimo_misbehave"))
        .unwrap();
    Arc::new(WasmTwrMimoLawFactory::new(
        law,
        vec![hertzforge_law_host::Param {
            key: "mode".into(),
            value: hertzforge_law_host::ParamValue::Choice(mode.into()),
        }],
        Duration::from_secs(10),
    ))
}

/// `cfg` run to its end on the 4 x 4 under `seed` then `rest`, every iterate
/// watched; each play's index, kind, rung and drive as played.
type Played = (u64, PlayKind, f64, Vec<f64>);

fn run_watched(
    cfg: MimoTwrConfig,
    seed: Arc<dyn MimoTwrLawFactory>,
    rest: Arc<dyn MimoTwrLawFactory>,
) -> (MimoTwrEngine, Vec<Played>, Vec<Seen>) {
    let s = TwrStructure::Linear4x4;
    let seen = Arc::new(Mutex::new(Vec::new()));
    let law = Arc::new(Watched {
        seed,
        rest,
        seen: seen.clone(),
    });
    let mut e = MimoTwrEngine::new(cfg, Arc::new(reference(s, SECTION, 11)), law, whole).unwrap();
    e.arm(Box::new(station(s)), table(s), StationClass::HertzforgeSim)
        .unwrap();
    e.identify().unwrap();
    let mut played = Vec::new();
    while e.state().0 != hertzforge_mimo_twr::RunState::Finished {
        if e.state().1 == hertzforge_mimo_twr::Phase::Holding {
            e.advance().unwrap();
            continue;
        }
        if e.play().is_err() {
            break;
        }
        for rec in e.take_play_records() {
            played.push((rec.play_index, rec.kind, rec.rung_db, rec.drives));
        }
    }
    let seen = seen.lock().unwrap().clone();
    (e, played, seen)
}

fn at(rung_db: f64) -> f64 {
    10f64.powf(rung_db / 20.0)
}

/// The largest end sample of any drive of `x` (records of `n` frames), V.
fn worst_end(x: &[f64], n: usize) -> f64 {
    x.chunks(n)
        .fold(0.0f64, |m, r| m.max(r[0].abs()).max(r[n - 1].abs()))
}

/// Under `matrix` on the 4 x 4, through the ladder to full level and three
/// repeats there: every play starts and ends at 0 V on every drive; the
/// drive in force each iterate is handed is exactly the drive the play
/// before it played, at 0 dB (the played drive is that drive times the
/// rung's scale, sample for sample); and each repeat replays the last
/// full-level drive sample for sample, not tapered again. Before the taper
/// these plays' ends stood at up to a few percent of the drive's peak.
#[test]
fn mimo_twr_every_play_starts_and_ends_at_rest_and_the_law_is_handed_back_the_drive_played() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.ladder.repeats = Repeats::Count { count: 3 };
    let (e, played, seen) = run_watched(cfg, builtin("matrix"), builtin("matrix"));
    let n = e.setup().unwrap().record_len;
    let end = e.end().unwrap();
    eprintln!(
        "{:?} {}: {} plays, {} iterates\n{}",
        end.outcome,
        end.detail,
        played.len(),
        seen.len(),
        plays_line(&e)
    );
    assert_eq!(end.outcome, Outcome::Completed, "{}", end.detail);
    assert!(played.len() >= 5 && !seen.is_empty());
    for (p, kind, rung, x) in &played {
        assert_eq!(worst_end(x, n), 0.0, "play {p} ({kind:?} at {rung} dB)");
    }
    for c in &seen {
        let (_, _, rung, x) = played
            .iter()
            .find(|q| q.0 == c.after_play)
            .expect("an iterate follows a play");
        let s = at(*rung);
        let handed: Vec<f64> = c.drive_in_force.iter().map(|v| v * s).collect();
        assert!(
            &handed == x,
            "after play {}: the drive handed back is not the drive played",
            c.after_play
        );
    }
    let repeats: Vec<_> = played.iter().filter(|q| q.1 == PlayKind::Repeat).collect();
    assert_eq!(repeats.len(), 3);
    let last_full = played
        .iter()
        .rfind(|q| q.1 != PlayKind::Repeat && q.2 == 0.0)
        .expect("a full-level play");
    for q in repeats {
        assert!(q.3 == last_full.3, "repeat {}: not the drive passed", q.0);
    }
}

/// A law file whose drive starts and ends with a step (the misbehaving
/// guest's `loud_ends`: the drive in force with each drive's first sample set
/// to its peak and its last to minus its peak) is played tapered and
/// recorded tapered: each play after the seed is the law's answer tapered to
/// rest, its ends at 0 V, and the run's record keeps that drive.
#[test]
fn mimo_twr_a_law_file_s_drive_with_loud_ends_is_played_and_recorded_tapered() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let (e, played, seen) = run_watched(cfg, builtin("matrix"), misbehave("loud_ends"));
    let st = e.setup().unwrap();
    let n = st.record_len;
    let rest = RestTaper::new(n, st.section_start, st.section_len).unwrap();
    eprintln!(
        "{} plays, {} iterates\n{}",
        played.len(),
        seen.len(),
        plays_line(&e)
    );
    assert!(!seen.is_empty(), "the law file was never iterated");
    let mut checked = 0;
    for c in &seen {
        let asked = worst_end(&c.answer, n);
        assert!(asked > 0.0, "after play {}: no loud end", c.after_play);
        // The play that drive was played in, if the run got to it.
        let Some((p, _, rung, x)) = played.iter().find(|q| q.0 == c.after_play + 1) else {
            continue;
        };
        let report = &e.reports()[*p as usize - 1];
        let mut tapered = c.answer.clone();
        rest.apply(&mut tapered);
        let top = tapered.iter().fold(0.0f64, |m, v| m.max(v.abs()));
        let off = x
            .iter()
            .zip(&tapered)
            .fold(0.0f64, |m, (y, t)| m.max((y / at(*rung) - t).abs()));
        eprintln!(
            "play {p}: the law's ends at {asked:.4} V of a {top:.4} V peak, played {:.1e} V, \
             the tapered answer within {off:.1e} V{}",
            worst_end(x, n),
            if report.limited { " (limited)" } else { "" }
        );
        assert_eq!(worst_end(x, n), 0.0, "play {p}");
        if !report.limited {
            assert!(off <= 1e-12 * top, "play {p}: {off:e} V of {top} V");
        }
        checked += 1;
    }
    assert!(checked >= 3, "{checked} answers of the law file played");
    let rec = e.record();
    let kept = rec.last_drive.expect("a drive kept");
    assert_eq!(worst_end(&kept, n), 0.0, "the record's drive");
    for rd in &rec.rung_drives {
        assert_eq!(
            worst_end(&rd.drive, n),
            0.0,
            "the drive kept for {} dB",
            rd.rung_db
        );
    }
}
