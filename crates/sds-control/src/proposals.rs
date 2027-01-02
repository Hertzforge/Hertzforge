//! What an agent client may put to a person for a yes or no, though only a person may do it
//! (schema/PROTOCOL.md, "Agent Seat", "Proposed Acts"): `seat.request` with kind `act` names
//! the call and its parameters, the person is shown both, and their `seat.approve` carries it
//! out as their own.

use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::Path;

/// A call an agent may propose.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Proposable {
    pub method: &'static str,
    /// The member that makes the call a person's, for a method an agent may send without it.
    pub with: Option<&'static str>,
    /// The call records the person's name (`operator`): the one who approves it, never one the
    /// agent wrote.
    pub operator: bool,
}

const fn p(method: &'static str) -> Proposable {
    Proposable {
        method,
        with: None,
        operator: false,
    }
}

const fn signed(method: &'static str) -> Proposable {
    Proposable {
        method,
        with: None,
        operator: true,
    }
}

const fn with(method: &'static str, member: &'static str) -> Proposable {
    Proposable {
        method,
        with: Some(member),
        operator: false,
    }
}

/// Never here: what starts, signs or releases a run or a series, the seat and its approvals,
/// every word about cables and calibration, and the acceptance of a run past the shaker's
/// ratings.
pub const PROPOSABLE: &[Proposable] = &[
    p("laws.import"),
    p("station.select"),
    // The answers at a review hold.
    p("mimo_random.override"),
    p("mimo_random.exclude"),
    with("mimo_random.iterate_prediction", "law"),
    p("mimo_mixed.override"),
    p("mimo_twr.resolve_hold"),
    with("mimo_shock.proceed", "acknowledge"),
    with("mimo_sine.proceed", "acknowledge"),
    signed("random.model.acknowledge"),
    signed("mimo_random.model.acknowledge"),
    signed("mixed.model.acknowledge"),
    signed("twr.model.acknowledge"),
    signed("model_finder.set_ceiling"),
    p("model_finder.set_protection"),
    p("series.build"),
    p("series.load"),
];

/// The entry for this call, if an agent may propose it.
pub fn of(method: &str, params: &Map<String, Value>) -> Option<&'static Proposable> {
    PROPOSABLE.iter().find(|x| {
        x.method == method
            && x.with
                .is_none_or(|w| params.get(w).is_some_and(|v| !v.is_null()))
    })
}

/// How an agent puts a call it may not make to a person, or nothing where it cannot.
pub fn remedy(method: &str, params: &Map<String, Value>) -> &'static str {
    match of(method, params) {
        Some(_) => {
            " Propose it with seat.request (kind \"act\", the method and its params): a person \
             who approves it carries it out."
        }
        None => "",
    }
}

/// An act as it was proposed.
#[derive(Debug, Clone, PartialEq)]
pub struct Act {
    pub method: String,
    pub params: Map<String, Value>,
    /// Each file the call names, with the SHA-256 of what it held when it was proposed.
    pub files: Vec<File>,
    /// The call's answer, once carried out.
    pub result: Value,
}

#[derive(Debug, Clone, PartialEq)]
pub struct File {
    pub param: String,
    pub path: String,
    pub sha256: String,
}

impl Act {
    pub fn to_json(&self) -> Value {
        json!({"method": self.method, "params": self.params,
               "files": self.files.iter().map(|f| json!({
                   "param": f.param, "path": f.path, "sha256": f.sha256,
               })).collect::<Vec<_>>(),
               "result": self.result})
    }

    /// The first file that no longer holds what it held when the act was proposed.
    pub fn changed(&self) -> Option<&File> {
        self.files
            .iter()
            .find(|f| sha256(Path::new(&f.path)).as_deref() != Some(f.sha256.as_str()))
    }
}

/// Every file `params` names that can be read, with its hash. A folder has none.
pub fn files(params: &Map<String, Value>) -> Vec<File> {
    crate::seat_protected::path_values(&Value::Object(params.clone()))
        .into_iter()
        .filter_map(|(param, path)| {
            let sha256 = sha256(Path::new(&path))?;
            Some(File {
                param,
                path,
                sha256,
            })
        })
        .collect()
}

fn sha256(path: &Path) -> Option<String> {
    if !path.is_file() {
        return None;
    }
    let mut h = Sha256::new();
    std::io::copy(&mut std::fs::File::open(path).ok()?, &mut h).ok()?;
    Some(h.finalize().iter().map(|b| format!("{b:02x}")).collect())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::seat::{self, Class};

    /// Everything that can be proposed is refused to an agent as a call of its own, so the
    /// list opens no second way to do it.
    #[test]
    fn only_what_an_agent_may_not_do_itself_is_proposed() {
        for x in PROPOSABLE {
            let m = seat::classify(x.method).expect(x.method);
            match x.with {
                None => assert!(m.person_only, "{}", x.method),
                Some(w) => assert!(
                    seat::HOLD_CHANGES.contains(&(x.method, w)),
                    "{} {w}",
                    x.method
                ),
            }
        }
    }

    /// What must stay a person's own hand is not on the list.
    #[test]
    fn what_starts_signs_or_speaks_of_cables_is_not_proposed() {
        for m in seat::TABLE.iter().filter(|m| m.person_only) {
            let kept = m.name.starts_with("seat.")
                || m.name.starts_with("calibrate.")
                || m.name.starts_with("sim.")
                || matches!(
                    m.name,
                    "series.sign"
                        | "series.start"
                        | "series.release"
                        | "model_finder.release"
                        | "model_finder.survey_again"
                        | "channels.apply"
                        | "station.addresses"
                );
            if kept {
                assert_eq!(of(m.name, &Map::new()), None, "{}", m.name);
            }
        }
        let arm: Map<String, Value> =
            serde_json::from_value(json!({"override_ack": "within margin"})).unwrap();
        assert_eq!(of("random.arm", &arm), None);
        assert_eq!(
            seat::classify("calibrate.confirm").unwrap().class,
            Class::PersonOnly
        );
    }
}
