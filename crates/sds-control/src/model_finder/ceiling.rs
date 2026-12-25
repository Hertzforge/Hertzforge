//! The ceiling a person types for an article: the highest level the climb may play on it.
//! A station that is not the simulator is not armed without one. It is bound to the run it is
//! typed on, and to the article, the unit and the setup of that run. Once the run
//! is armed it is only ever lowered.

use super::config::WireFinder;
use super::run::refuse;
use crate::protocol::{num, MethodError};
use crate::stored_model::Signed;
use crate::table::row_json;
use hertzforge_article_model::canonical_form;
use hertzforge_article_model::header::{ClimbTyped, ClimbTypedCeiling, Time};
use hertzforge_channel_table::ChannelTable;
use hertzforge_model_finder::TypedCeiling;
use hertzforge_module_abi::StationClass;
use serde_json::{json, Value};
use std::sync::Arc;

/// The refusal of an arm without one.
pub const NOT_TYPED: &str = "ceiling_not_typed";
/// The refusal of a higher one once the run is armed.
pub const RAISE: &str = "ceiling_raise";

/// Whether a run on this station needs one: on every station but the simulator, the emulated
/// ones included.
pub fn needed(class: StationClass) -> bool {
    class != StationClass::HertzforgeSim
}

/// What a ceiling is typed for.
#[derive(Debug, Clone, PartialEq)]
pub struct For {
    pub design: String,
    pub part_number: Option<String>,
    pub unit: Option<String>,
    /// The hash of the channel table and the configuration.
    pub setup_sha256: String,
}

fn hash(v: &Value) -> String {
    hertzforge_article_model::sha256(&canonical(v))
}

fn canonical(v: &Value) -> Vec<u8> {
    // A value of the protocol always has a canonical form; its own text is as good otherwise.
    canonical_form(&v.to_string()).unwrap_or_else(|_| v.to_string().into_bytes())
}

impl For {
    pub fn of(w: &WireFinder, table: &ChannelTable) -> For {
        let rows: Vec<Value> = table.channels.iter().map(row_json).collect();
        For {
            design: w.stated.design.name.clone(),
            part_number: w.stated.design.part_number.clone(),
            unit: w.stated.unit.as_ref().map(|u| u.serial.clone()),
            setup_sha256: hash(&json!({"channels": rows, "config": w.raw})),
        }
    }

    fn json(&self) -> Value {
        json!({"design": self.design, "part_number": self.part_number, "unit": self.unit,
               "setup_sha256": self.setup_sha256})
    }
}

/// One as it was typed.
#[derive(Debug, Clone, PartialEq)]
pub struct Given {
    /// Percent of the highest test in the series, in amplitude.
    pub percent: f64,
    pub by: Signed,
    pub reason: String,
}

impl Given {
    fn json(&self) -> Value {
        json!({"percent": num(self.percent), "by": self.by.name, "seat": self.by.seat,
               "reason": self.reason, "at_unix": num(self.by.at_unix)})
    }
}

/// The ceiling typed for a run, before it is armed.
#[derive(Debug, Clone, PartialEq)]
pub struct Typed {
    pub on: For,
    pub given: Given,
}

/// The rule: a run on `class` has a ceiling that a person typed for what it is about to play
/// on. It stands behind [`super::simulator_only`], which is asked first.
pub fn rule(class: StationClass, typed: Option<&Typed>, now: &For) -> Result<(), MethodError> {
    if !needed(class) {
        return Ok(());
    }
    match typed {
        None => Err(refuse(
            NOT_TYPED,
            "No ceiling has been typed for this article. Under Ceiling for This Article, type \
             the highest level the climb may play and your name. Then arm.",
        )),
        Some(t) if t.on != *now => Err(refuse(
            NOT_TYPED,
            "The ceiling was typed for another article, unit or setup. Type it again for this \
             one under Ceiling for This Article, with your name. Then arm.",
        )),
        Some(_) => Ok(()),
    }
}

/// The typed ceiling of a run as it goes on.
#[derive(Debug)]
pub struct InForce {
    pub on: For,
    /// Each time it was typed, in order. The last is in force.
    pub given: Vec<Given>,
    /// The highest level the climb played.
    pub highest_percent: Option<f64>,
    /// The engine's own, once the run is armed.
    pub engine: Option<Arc<TypedCeiling>>,
}

impl InForce {
    pub fn new(t: Typed) -> InForce {
        InForce {
            on: t.on,
            given: vec![t.given],
            highest_percent: None,
            engine: None,
        }
    }

    pub fn percent(&self) -> f64 {
        self.given.last().map_or(0.0, |g| g.percent)
    }

    /// Hold the engine to the last one typed.
    pub fn settle(&self) {
        if let Some(e) = &self.engine {
            e.lower(self.percent() / 100.0);
        }
    }

    pub fn json(&self) -> Value {
        json!({"for": self.on.json(),
               "given": self.given.iter().map(Given::json).collect::<Vec<_>>(),
               "highest_percent": self.highest_percent.map(num)})
    }

    /// As the stored model keeps it.
    pub fn stored(&self, utc_offset_s: Option<i64>) -> ClimbTypedCeiling {
        ClimbTypedCeiling {
            design: self.on.design.clone(),
            part_number: self.on.part_number.clone(),
            unit: self.on.unit.clone(),
            setup_sha256: self.on.setup_sha256.clone(),
            typed: (self.given.iter())
                .map(|g| ClimbTyped {
                    share: g.percent / 100.0,
                    by: g.by.name.clone(),
                    seat: g.by.seat.clone(),
                    reason: g.reason.clone(),
                    time: Time {
                        unix: g.by.at_unix,
                        utc_offset_s,
                    },
                })
                .collect(),
            highest_share: None,
        }
    }
}
