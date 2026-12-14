//! The catalog entries of the MIMO TWR world and what the law picker shows
//! for each law: id, name, version, where it comes from, its parameters
//! (kind, range, default and unit), the shapes it accepts, whether it changes
//! its model, the longest record, whether it accepts a segmented call, the
//! values it reports, where it stands on the check, and for a built-in law
//! its stated limit.
//!
//! The shared catalog entry has no field for the shapes, the model, the
//! record or the segmenting, so [`TwrMimoEntry`] carries them beside it.

use crate::check::MimoTwrCheckCase;
use crate::wasm::core_shape;
use hertzforge_law_host::{
    ChoiceSpec, DiagnosticSpec, IntegerSpec, LawIdentity, LoadedTwrMimoLaw, Manifest, NumberSpec,
    ParamKind, ParamSpec,
};
use hertzforge_law_sdk::twr_mimo::builtin::{self, Knob, LawDecl};
use hertzforge_mimo_twr::{shape_name, MimoShape};
use hertzforge_random_laws::{CatalogEntry, CheckStatus, LawCatalog, LawWorld};

/// The built-in laws that run on the simulator only, whatever their check
/// record: the arm gate refuses them on hardware. `gradient`'s step is too
/// small (it reaches full level but stays far over the gate), `paired`
/// ignores the coupling between pairs, `followed` moves its model during
/// the run, which has been shown on simulated structures only, and
/// `tempered`'s evidence is one narrow result on simulated structures.
pub const SIMULATOR_ONLY: [&str; 4] = ["gradient", "paired", "followed", "tempered"];

/// Why a built-in of [`SIMULATOR_ONLY`] stays off hardware, in words that
/// follow "on the simulator only: ", or `None` for any other law.
pub fn simulator_only_reason(id: &str) -> Option<&'static str> {
    match id {
        "gradient" => {
            Some("its first step is too small: it reaches full level but stays far over the gate")
        }
        "paired" => {
            Some("it ignores the coupling between pairs, so it fails on a coupled structure")
        }
        "followed" => Some(
            "it moves its model during the run, which has been shown on simulated structures only",
        ),
        "tempered" => Some("its evidence is one narrow result on simulated structures"),
        _ => None,
    }
}

/// A scored check case a built-in law fails at its defaults, the requirement
/// it fails on (the check's name for it), and why.
#[derive(Debug, Clone, PartialEq)]
pub struct KnownFailure {
    /// The case.
    pub case: MimoTwrCheckCase,
    /// The requirement it fails on, by the check's name (`ran`,
    /// `converges` and the rest).
    pub requirement: &'static str,
    /// Why it fails, in words, with the numbers the check measured.
    pub why: &'static str,
}

/// The scored check cases a built-in law fails at its defaults, as the check
/// in force ran them on the simulator. At `mimo-twr-check 8` (2026-12-02,
/// every envelope at 1 point out) `matrix`, with its growth limits at 120,
/// 120 and 40 dB, passed every
/// scored case natively and as its law file, so it states none; the list
/// is kept so a case it comes to fail is stated here. `matrix` arms on
/// hardware as a built-in; `gradient` and `paired` run on the simulator
/// only ([`SIMULATOR_ONLY`]) and have none listed here. Empty for any other
/// id.
pub fn known_failures(_id: &str) -> Vec<KnownFailure> {
    Vec::new()
}

/// A built-in declaration as the host's manifest.
pub fn host_manifest(d: &LawDecl) -> Manifest {
    Manifest {
        name: d.name.into(),
        version: d.version.into(),
        author: builtin::AUTHOR.into(),
        summary: d.summary.into(),
        params: d
            .params
            .iter()
            .map(|p| ParamSpec {
                key: p.key.into(),
                label: p.label.into(),
                help: p.help.into(),
                kind: match p.knob {
                    Knob::Number {
                        unit,
                        min,
                        max,
                        step,
                        default,
                    } => ParamKind::Number(NumberSpec {
                        unit: unit.into(),
                        min,
                        max,
                        step,
                        default,
                    }),
                    Knob::Integer {
                        unit,
                        min,
                        max,
                        default,
                    } => ParamKind::Integer(IntegerSpec {
                        unit: unit.into(),
                        min,
                        max,
                        step: 1,
                        default,
                    }),
                    Knob::Toggle(d) => ParamKind::Toggle(d),
                    Knob::Choice { options, default } => ParamKind::Choice(ChoiceSpec {
                        options: options.iter().map(|o| (*o).to_string()).collect(),
                        default: default.into(),
                    }),
                },
            })
            .collect(),
        diagnostics: d
            .values
            .iter()
            .map(|v| DiagnosticSpec {
                key: v.key.into(),
                label: v.label.into(),
                unit: v.unit.into(),
                help: v.help.into(),
            })
            .collect(),
    }
}

/// One MIMO TWR law in the catalog: the shared entry, and what this world
/// adds to it.
#[derive(Debug, Clone, PartialEq)]
pub struct TwrMimoEntry {
    /// The shared catalog entry (id, identity, manifest, check, world).
    pub entry: CatalogEntry,
    /// The shapes the law accepts.
    pub shapes: Vec<MimoShape>,
    /// Whether the law changes its model as the run goes.
    pub changes_model: bool,
    /// The longest record it accepts, frames.
    pub max_record_len: usize,
    /// Whether it accepts a record split into segments.
    pub segmented: bool,
}

impl TwrMimoEntry {
    /// The shapes' wire names.
    pub fn shape_names(&self) -> Vec<&'static str> {
        self.shapes.iter().map(|s| shape_name(*s)).collect()
    }
}

/// The catalog entry of a built-in law.
pub fn builtin_entry(d: &LawDecl) -> TwrMimoEntry {
    let manifest = host_manifest(d);
    TwrMimoEntry {
        entry: CatalogEntry {
            id: d.id.into(),
            identity: LawIdentity {
                name: manifest.name.clone(),
                version: manifest.version.clone(),
                author: manifest.author.clone(),
                sha256: String::new(),
            },
            manifest,
            builtin: true,
            check: CheckStatus::BuiltIn,
            world: LawWorld::TwrMimo,
            mimo: None,
            live: Vec::new(),
        },
        shapes: d
            .shapes
            .iter()
            .map(|s| crate::native::core_shape(*s))
            .collect(),
        changes_model: d.changes_model,
        max_record_len: d.max_record_len,
        segmented: d.segmented,
    }
}

fn file_entry(e: CatalogEntry, law: &LoadedTwrMimoLaw) -> TwrMimoEntry {
    let m = law.manifest();
    TwrMimoEntry {
        entry: e,
        shapes: m.shapes.iter().map(|s| core_shape(*s)).collect(),
        changes_model: m.changes_model,
        max_record_len: m.max_record_len,
        segmented: m.segmented,
    }
}

/// Every MIMO TWR law in `catalog`: the built-ins first (`matrix`, the
/// default, then `gradient` and `paired`), then the imported law files.
pub fn entries(catalog: &LawCatalog) -> Vec<TwrMimoEntry> {
    let mut out: Vec<TwrMimoEntry> = builtin::ALL.iter().map(builtin_entry).collect();
    for e in catalog.twr_mimo_entries() {
        if let Some(l) = catalog.twr_mimo_law(&e.id) {
            out.push(file_entry(e, l));
        }
    }
    out
}

/// The stated limit of a built-in law, in plain words. No built-in law has
/// run on a shaker; the limits are what each law's form implies, and the
/// check cases each fails are in [`known_failures`]. `None` for an id that is not a
/// built-in law.
pub fn limits(id: &str) -> Option<&'static str> {
    Some(match id {
        "matrix" => {
            "This law assumes the structure responds at test level as it did during the \
             low-level identification. On a structure that changes with level it corrects \
             toward the identified structure, not the one under test, and a resonance that has \
             moved can be over- or under-driven. Where the identification is poorly \
             conditioned the regularization limits the correction, so those frequencies may \
             not reach the reference."
        }
        "gradient" => {
            "No inverse is formed, so nothing is amplified where the setup is ill-conditioned, \
             but it is slow in weak directions: a frequency where the drives barely reach the \
             controls may take many plays to come up, or not come up within a rung's plays."
        }
        "paired" => {
            "No model of the coupling between pairs: each drive is corrected from its own \
             control through that pair's response only. It is for structures whose pairs are \
             weakly coupled; on a strongly coupled structure it is expected to fail, which is \
             what it is there to show. It refuses a setup with more drives than controls. It \
             is the template to start a law from."
        }
        "followed" => {
            "It moves its model toward what the plays measure, so it learns only on lines \
             the plays excite, and only from a control whose coherence in the play is at or \
             over the setup's coherence floor; a model moved by noise or distortion corrects \
             toward the wrong structure. It needs the measurement noise stated (a parameter), since the \
             setup does not carry it. Under a segmented call the model moves once per play, \
             after the last segment, so a long record learns one play late. It holds the last \
             play's spectra between plays and refuses a setup it could not hold."
        }
        "tempered" => {
            "It guards against the error growing; it does not learn the structure. Where the \
             structure has moved from its identification it lowers the gain and steps bands \
             back to their best drive, which keeps a run from diverging but does not bring the \
             error down faster than matrix. It reads the identification's coherence against \
             the setup's coherence floor, so a poor identification gives it a small gain. Under a segmented call each segment \
             keeps its own rule. It holds the best drive of each band between plays and \
             refuses a setup it could not hold."
        }
        _ => return None,
    })
}

/// What the law picker shows for one law.
#[derive(Debug, Clone, PartialEq)]
pub struct LawFacts {
    /// What a choice names the law by: a built-in id or a file's SHA-256.
    pub id: String,
    /// Name, version, author and file hash (empty for a built-in).
    pub identity: LawIdentity,
    /// The world: always `twr_mimo`.
    pub world: LawWorld,
    /// Whether the law is built into the program.
    pub builtin: bool,
    /// One paragraph on what it does.
    pub summary: String,
    /// The parameters the operator may set, with kind, range, default and
    /// unit.
    pub params: Vec<ParamSpec>,
    /// The shapes it accepts.
    pub shapes: Vec<MimoShape>,
    /// Whether it changes its model as the run goes.
    pub changes_model: bool,
    /// The longest record it accepts, frames.
    pub max_record_len: usize,
    /// Whether it accepts a record split into segments.
    pub segmented: bool,
    /// The values it reports.
    pub values: Vec<String>,
    /// Where it stands on its check.
    pub check: CheckStatus,
    /// Its stated limit, for a built-in law.
    pub limits: Option<&'static str>,
    /// Whether it runs on the simulator only ([`SIMULATOR_ONLY`]).
    pub simulator_only: bool,
    /// The scored check cases a built-in law fails ([`known_failures`]).
    pub known_failures: Vec<KnownFailure>,
}

fn facts_of(e: TwrMimoEntry) -> LawFacts {
    let builtin = e.entry.builtin;
    let id = e.entry.id;
    LawFacts {
        limits: if builtin { limits(&id) } else { None },
        simulator_only: builtin && SIMULATOR_ONLY.contains(&id.as_str()),
        known_failures: if builtin {
            known_failures(&id)
        } else {
            Vec::new()
        },
        id,
        summary: e.entry.manifest.summary.clone(),
        params: e.entry.manifest.params.clone(),
        values: e
            .entry
            .manifest
            .diagnostics
            .iter()
            .map(|d| d.key.clone())
            .collect(),
        identity: e.entry.identity,
        world: LawWorld::TwrMimo,
        builtin,
        shapes: e.shapes,
        changes_model: e.changes_model,
        max_record_len: e.max_record_len,
        segmented: e.segmented,
        check: e.entry.check,
    }
}

/// The facts of a built-in law.
pub fn builtin_facts(d: &LawDecl) -> LawFacts {
    facts_of(builtin_entry(d))
}

/// The facts of a law file, with its check status.
pub fn file_facts(law: &LoadedTwrMimoLaw, check: CheckStatus) -> LawFacts {
    let m = law.manifest();
    facts_of(TwrMimoEntry {
        entry: CatalogEntry {
            id: law.identity().sha256.clone(),
            identity: law.identity().clone(),
            manifest: m.law.clone(),
            builtin: false,
            check,
            world: LawWorld::TwrMimo,
            mimo: None,
            live: Vec::new(),
        },
        shapes: m.shapes.iter().map(|s| core_shape(*s)).collect(),
        changes_model: m.changes_model,
        max_record_len: m.max_record_len,
        segmented: m.segmented,
    })
}

/// The facts of every MIMO TWR law in `catalog`, built-ins first.
pub fn all_facts(catalog: &LawCatalog) -> Vec<LawFacts> {
    entries(catalog).into_iter().map(facts_of).collect()
}
