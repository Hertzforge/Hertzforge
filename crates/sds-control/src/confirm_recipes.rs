//! Confirmation runs as analysis recipes: the [`ConfirmProvider`] a sequence's
//! `confirm` steps use (schema/PROTOCOL.md, "Sequences").
//!
//! A confirm step names an analysis recipe (`setup.low_level_probe`,
//! `setup.in_axis_polarity`, `setup.teds`, `setup.truth_gauge`,
//! `setup.amplifier_projection`, or a lab's own) at a pinned version. Before a series
//! starts, [`ConfirmProvider::check`] asks the analysis service for the recipe
//! (`recipe.get`): it must be there at that version and digest, ready (a recipe that
//! waits, such as the MIMO geometry check, is unavailable, with what it waits on),
//! and take every parameter the step gives. In the series, the recipe is asked for
//! again (its digest, pinned for the run, and its defaults), `recipe.run` runs it on
//! the run folder the step names, and the verdict must answer what was asked
//! ([`verdict_answers_request`]: that recipe, version and digest, that folder, those
//! parameters) and be one the analysis service judged, unchanged (`recipe.verify`
//! says its seal is genuine). Anything else fails closed. The verdict, whole, is the
//! step's evidence, and [`crate::sequence::judge_recipe_verdict`] decides: only a
//! pass on the recipe's own (or tightened) limits passes, or on limits the step
//! names in `loosen`.
//!
//! An answer that is not the protocol's (not JSON, a response to another request, a
//! frame of an unknown type) ends the question at once, as a failure, rather than
//! waiting out the timeout.
//!
//! The analysis service is asked on its people's listener on this computer
//! (`ws://127.0.0.1:8791/` unless the service is started with another), one
//! connection per question, as a person's client: the control service names only
//! folders of its own runs, or folders inside its data or records folder.

use crate::sequence::{judge_recipe_verdict, Answer, ConfirmProvider, ConfirmStep, Verdict};
use futures_util::{SinkExt, StreamExt};
use serde_json::{json, Map, Value};
use std::time::Duration;
use tokio_tungstenite::tungstenite::Message;

/// The analysis service's people's listener on this computer, by default.
pub const ANALYSIS_URL: &str = "ws://127.0.0.1:8791/";

/// How long a recipe is given to run (`recipe.run`).
const RUN_TIMEOUT: Duration = Duration::from_secs(300);
/// How long a question about a recipe is given (`recipe.get`).
const ASK_TIMEOUT: Duration = Duration::from_secs(10);

/// Confirmation runs carried out by the analysis service's recipes.
pub struct AnalysisRecipes {
    url: String,
    address: String,
    ask_timeout: Duration,
    run_timeout: Duration,
}

/// An answer from the analysis service: its result, or its error.
enum Reply {
    Result(Value),
    Error(Value),
}

impl AnalysisRecipes {
    /// The analysis service at `url`, a `ws://` address on this computer
    /// (127.0.0.1, ::1 or localhost); anything else is refused.
    pub fn new(url: &str) -> Result<AnalysisRecipes, String> {
        let rest = url
            .strip_prefix("ws://")
            .ok_or_else(|| format!("{url}: the analysis service is a ws:// address"))?;
        let address = rest.split('/').next().unwrap_or_default().to_owned();
        let host = match address.rsplit_once(':') {
            Some((h, p)) if p.parse::<u16>().is_ok() => h,
            _ => return Err(format!("{url}: the address names a host and a port")),
        };
        if !matches!(host, "127.0.0.1" | "[::1]" | "localhost") {
            return Err(format!(
                "{url}: the analysis service is asked only on this computer (127.0.0.1, [::1] \
                 or localhost)"
            ));
        }
        Ok(AnalysisRecipes {
            url: url.to_owned(),
            address,
            ask_timeout: ASK_TIMEOUT,
            run_timeout: RUN_TIMEOUT,
        })
    }

    /// The same, giving a question (`ask`) and a recipe's run (`run`) other times to
    /// answer in than the defaults (10 s and 300 s).
    pub fn with_timeouts(mut self, ask: Duration, run: Duration) -> AnalysisRecipes {
        self.ask_timeout = ask;
        self.run_timeout = run;
        self
    }

    /// One request on a connection of its own.
    async fn ask(&self, method: &str, params: Value, wait: Duration) -> Result<Reply, String> {
        let work = async {
            let stream = tokio::net::TcpStream::connect(&self.address)
                .await
                .map_err(|e| {
                    format!(
                        "the analysis service at {} cannot be reached: {e}",
                        self.url
                    )
                })?;
            let (mut ws, _) = tokio_tungstenite::client_async(self.url.as_str(), stream)
                .await
                .map_err(|e| format!("the analysis service at {} did not answer: {e}", self.url))?;
            let request = json!({"type": "request", "id": 1, "method": method, "params": params});
            ws.send(Message::Text(request.to_string()))
                .await
                .map_err(|e| format!("{method} could not be sent: {e}"))?;
            let malformed = |what: &str| {
                format!(
                    "{method}: the analysis service at {} answered {what}, not the protocol's \
                     answer",
                    self.url
                )
            };
            while let Some(frame) = ws.next().await {
                let frame = frame.map_err(|e| format!("{method}: the connection failed: {e}"))?;
                let text = match frame {
                    Message::Text(text) => text,
                    Message::Ping(_) | Message::Pong(_) => continue,
                    Message::Close(_) => break,
                    _ => return Err(malformed("a frame that is not text")),
                };
                let m = serde_json::from_str::<Value>(&text)
                    .map_err(|_| malformed("text that is not JSON"))?;
                match m["type"].as_str() {
                    Some("hello" | "event") => continue,
                    Some("response") if m["id"] == 1 => {
                        let _ = ws.close(None).await;
                        return match (m.get("result"), m.get("error")) {
                            (Some(r), None) => Ok(Reply::Result(r.clone())),
                            (None, Some(e)) => Ok(Reply::Error(e.clone())),
                            _ => Err(malformed("a response with neither a result nor an error")),
                        };
                    }
                    Some("response") => return Err(malformed("a response to another request")),
                    _ => return Err(malformed("a message of no type it knows")),
                }
            }
            Err(format!(
                "the analysis service closed before it answered {method}"
            ))
        };
        tokio::time::timeout(wait, work).await.unwrap_or_else(|_| {
            Err(format!(
                "{method} had no answer within {} s",
                wait.as_secs()
            ))
        })
    }
}

fn said(e: &Value) -> String {
    e["message"].as_str().unwrap_or("refused").to_owned()
}

impl ConfirmProvider for AnalysisRecipes {
    /// A recipe id (dotted lowercase words); whether the analysis service has it is
    /// [`ConfirmProvider::check`]'s question.
    fn knows(&self, name: &str) -> bool {
        let words: Vec<&str> = name.split('.').collect();
        words.len() >= 2
            && words.iter().all(|w| {
                w.chars().next().is_some_and(|c| c.is_ascii_lowercase())
                    && w.chars()
                        .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == '_')
            })
    }

    fn check<'a>(&'a self, step: &'a ConfirmStep) -> Answer<'a, Vec<(&'static str, String)>> {
        Box::pin(async move {
            let name = &step.name;
            let mut out = Vec::new();
            let Some(version) = step.version else {
                out.push((
                    "confirm_unpinned",
                    format!(
                        "The confirm step names no \"version\" of {name}; a confirmation runs a \
                         recipe at a pinned version."
                    ),
                ));
                return Ok(out);
            };
            if step.run.is_none() {
                out.push((
                    "no_run_to_confirm",
                    format!(
                        "The confirm step of {name} comes before any run step and names no run \
                         folder (\"run\")."
                    ),
                ));
            }
            if step.criteria.as_object().is_some_and(|c| !c.is_empty()) {
                out.push((
                    "confirm_criteria_unused",
                    format!(
                        "{name}'s pass criteria are the recipe's own; the step gives them as \
                         \"parameters\", not \"criteria\"."
                    ),
                ));
            }
            let recipe = match self
                .ask(
                    "recipe.get",
                    json!({"id": name, "version": version}),
                    self.ask_timeout,
                )
                .await
            {
                Err(e) => {
                    out.push(("confirm_provider_unreachable", e));
                    return Ok(out);
                }
                Ok(Reply::Error(e)) => {
                    out.push((
                        "unknown_confirmation",
                        format!(
                            "The analysis service has no {name} version {version}: {}",
                            said(&e)
                        ),
                    ));
                    return Ok(out);
                }
                Ok(Reply::Result(r)) => r["recipe"].clone(),
            };
            if recipe["status"] != "ready" {
                out.push((
                    "confirmation_unavailable",
                    format!(
                        "{name} version {version} is listed but not available: it waits on {}.",
                        recipe["waits_on"].as_str().unwrap_or("something it names")
                    ),
                ));
            }
            if let Some(d) = &step.digest {
                if recipe["digest"].as_str() != Some(d.as_str()) {
                    out.push((
                        "confirm_digest_mismatch",
                        format!(
                            "{name} version {version} has the digest {}, not {d}.",
                            recipe["digest"]
                        ),
                    ));
                }
            }
            let known = recipe["parameters"]
                .as_object()
                .cloned()
                .unwrap_or_default();
            for k in step.parameters.keys().filter(|k| !known.contains_key(*k)) {
                out.push((
                    "confirm_parameter_unknown",
                    format!(
                        "{name} has no parameter \"{k}\" (it takes {}).",
                        known.keys().cloned().collect::<Vec<_>>().join(", ")
                    ),
                ));
            }
            Ok(out)
        })
    }

    fn confirm<'a>(
        &'a self,
        step: &'a ConfirmStep,
        run: Option<&'a str>,
        inputs: &'a Map<String, Value>,
    ) -> Answer<'a, Verdict> {
        Box::pin(async move {
            let name = &step.name;
            let run = run.ok_or("the step names no run folder")?;
            // The recipe as it is now: its digest, pinned for the run, and its defaults.
            let recipe = match self
                .ask(
                    "recipe.get",
                    json!({"id": name, "version": step.version}),
                    self.ask_timeout,
                )
                .await?
            {
                Reply::Error(e) => return Err(format!("recipe.get was refused: {}", said(&e))),
                Reply::Result(r) => r["recipe"].clone(),
            };
            let digest = recipe["digest"]
                .as_str()
                .ok_or("recipe.get gave the recipe no digest")?
                .to_owned();
            if step.digest.as_deref().is_some_and(|d| d != digest) {
                return Err(format!(
                    "{name} has the digest {digest}, not the one the step pins"
                ));
            }
            let mut asked = recipe["parameters"]
                .as_object()
                .cloned()
                .unwrap_or_default();
            asked.extend(step.parameters.clone());
            let params = json!({"id": name, "version": step.version, "run": run,
                                "inputs": inputs, "parameters": step.parameters,
                                "digest": digest});
            let v = match self.ask("recipe.run", params, self.run_timeout).await? {
                Reply::Error(e) => return Err(format!("recipe.run was refused: {}", said(&e))),
                Reply::Result(v) => v,
            };
            let failed = |summary: String| {
                Ok(Verdict {
                    passed: false,
                    summary,
                    evidence: v.clone(),
                })
            };
            if let Err(why) = verdict_answers_request(step, run, &digest, &asked, &v) {
                return failed(format!(
                    "{name}: the verdict does not answer what was asked ({why}), so it counts \
                     as a failure"
                ));
            }
            let genuine = self
                .ask("recipe.verify", json!({ "verdict": v }), self.ask_timeout)
                .await;
            match genuine {
                Ok(Reply::Result(r)) if r["genuine"] == json!(true) => {}
                Ok(Reply::Result(_)) => {
                    return failed(format!(
                        "{name}: the analysis service does not know the verdict's seal (it did \
                         not judge this verdict, or it was changed), so it counts as a failure"
                    ))
                }
                Ok(Reply::Error(e)) => {
                    return failed(format!(
                        "{name}: the verdict's seal could not be verified ({}), so it counts as \
                         a failure",
                        said(&e)
                    ))
                }
                Err(e) => {
                    return failed(format!(
                        "{name}: the verdict's seal could not be verified ({e}), so it counts as \
                         a failure"
                    ))
                }
            }
            Ok(match judge_recipe_verdict(step, &v) {
                Ok(summary) => Verdict {
                    passed: true,
                    summary,
                    evidence: v,
                },
                Err(summary) => Verdict {
                    passed: false,
                    summary,
                    evidence: v,
                },
            })
        })
    }
}

/// Whether the verdict `v` answers the request it was asked for: recipe `step.name`
/// at `step.version` and `digest`, judged on the folder `run` with the parameters
/// `asked` (the recipe's defaults with the step's own), every one and no other.
/// Numbers are compared as the verdict rounds them (to 5 significant digits).
pub fn verdict_answers_request(
    step: &ConfirmStep,
    run: &str,
    digest: &str,
    asked: &Map<String, Value>,
    v: &Value,
) -> Result<(), String> {
    let r = &v["recipe"];
    if r["id"].as_str() != Some(step.name.as_str()) {
        return Err(format!("it is of the recipe {}", r["id"]));
    }
    if step.version.is_none() || r["version"].as_u64() != step.version {
        return Err(format!("it is of version {}", r["version"]));
    }
    if r["digest"].as_str() != Some(digest) {
        return Err(format!("it is of the digest {}", r["digest"]));
    }
    let folder = v["data"]["run_folder"].as_str().unwrap_or_default();
    if !same_folder(folder, run) {
        return Err(format!("it judged the folder {folder:?}, not {run}"));
    }
    let Some(given) = v["parameters"].as_object() else {
        return Err("it gives no parameters".into());
    };
    let mut names: Vec<&String> = given.keys().chain(asked.keys()).collect();
    names.sort();
    names.dedup();
    for k in names {
        match (given.get(k), asked.get(k)) {
            (Some(a), Some(b)) if same_value(a, b) => {}
            (a, b) => {
                return Err(format!(
                    "its parameter {k} is {}, asked {}",
                    a.unwrap_or(&Value::Null),
                    b.unwrap_or(&Value::Null)
                ))
            }
        }
    }
    Ok(())
}

fn same_folder(a: &str, b: &str) -> bool {
    if a.is_empty() {
        return false;
    }
    a == b
        || matches!((std::fs::canonicalize(a), std::fs::canonicalize(b)),
                    (Ok(x), Ok(y)) if x == y)
}

/// Two parameter values alike as the verdict rounds numbers (5 significant digits).
fn same_value(a: &Value, b: &Value) -> bool {
    match (a, b) {
        (Value::Number(x), Value::Number(y)) => {
            let (x, y) = (
                x.as_f64().unwrap_or(f64::NAN),
                y.as_f64().unwrap_or(f64::NAN),
            );
            x == y || (x - y).abs() <= 1e-4 * x.abs().max(y.abs())
        }
        (Value::Array(x), Value::Array(y)) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| same_value(p, q))
        }
        (Value::Object(x), Value::Object(y)) => {
            x.len() == y.len()
                && x.iter()
                    .all(|(k, p)| y.get(k).is_some_and(|q| same_value(p, q)))
        }
        _ => a == b,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_an_address_on_this_computer_is_asked() {
        assert!(AnalysisRecipes::new(ANALYSIS_URL).is_ok());
        assert!(AnalysisRecipes::new("ws://localhost:9000/").is_ok());
        assert!(AnalysisRecipes::new("ws://[::1]:9000/").is_ok());
        for bad in [
            "ws://10.0.0.2:8791/",
            "wss://127.0.0.1:8791/",
            "ws://127.0.0.1/",
            "ws://example.com:8791/",
        ] {
            assert!(AnalysisRecipes::new(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn a_recipe_id_is_dotted_lowercase_words() {
        let p = AnalysisRecipes::new(ANALYSIS_URL).unwrap();
        assert!(p.knows("setup.truth_gauge") && p.knows("lab.probe_2"));
        assert!(!p.knows("sweep check") && !p.knows("setup") && !p.knows("Setup.x"));
    }

    #[test]
    fn a_verdict_answers_only_the_request_it_was_asked() {
        let step = ConfirmStep {
            name: "setup.truth_gauge".into(),
            criteria: Value::Null,
            version: Some(1),
            digest: None,
            run: None,
            inputs: Vec::new(),
            parameters: Map::new(),
            loosen: Vec::new(),
        };
        let asked: Map<String, Value> = serde_json::from_value(
            json!({"gauge": 3, "level_tol_db": [-1, 1], "segment_s": 1.0 / 3.0}),
        )
        .unwrap();
        let good = json!({"recipe": {"id": "setup.truth_gauge", "version": 1, "digest": "d1"},
                          "data": {"run_folder": "/data/run 1"},
                          "parameters": {"gauge": 3, "level_tol_db": [-1.0, 1.0],
                                         "segment_s": 0.33333}});
        let check = |v: &Value| verdict_answers_request(&step, "/data/run 1", "d1", &asked, v);
        assert_eq!(check(&good), Ok(()));
        for (path, value, words) in [
            ("/recipe/id", json!("setup.teds"), "recipe"),
            ("/recipe/version", json!(2), "version 2"),
            ("/recipe/digest", json!("d2"), "digest"),
            ("/data/run_folder", json!("/data/run 0"), "folder"),
            ("/data/run_folder", Value::Null, "folder"),
            ("/parameters/gauge", json!(2), "gauge is 2"),
            ("/parameters/level_tol_db", json!([-3, 3]), "level_tol_db"),
            ("/parameters/segment_s", json!(0.3334), "segment_s"),
            ("/parameters/extra", json!(1), "extra is 1"),
            ("/parameters", json!("all"), "no parameters"),
        ] {
            let mut v = good.clone();
            let (parent, key) = path.rsplit_once('/').unwrap();
            let at = if parent.is_empty() {
                &mut v
            } else {
                v.pointer_mut(parent).unwrap()
            };
            at[key] = value;
            let e = check(&v).expect_err(path);
            assert!(e.contains(words), "{path}: {e}");
        }
        let mut short = good.clone();
        short["parameters"].as_object_mut().unwrap().remove("gauge");
        assert!(check(&short).unwrap_err().contains("gauge is null"));
    }
}
