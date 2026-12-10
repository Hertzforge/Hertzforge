//! Confirmation runs as analysis recipes: the [`ConfirmProvider`] a sequence's
//! `confirm` steps use (schema/PROTOCOL.md, "Sequences").
//!
//! A confirm step names an analysis recipe (`setup.low_level_probe`,
//! `setup.in_axis_polarity`, `setup.teds`, `setup.truth_gauge`,
//! `setup.amplifier_projection`, or a lab's own) at a pinned version. Before a series
//! starts, [`ConfirmProvider::check`] asks the analysis service for the recipe
//! (`recipe.get`): it must be there at that version and digest, ready (a recipe that
//! waits, such as the MIMO geometry check, is unavailable, with what it waits on),
//! and take every parameter the step gives. In the series, `recipe.run` runs it on
//! the run folder the step names; its sealed verdict, whole, is the step's evidence,
//! and [`crate::sequence::judge_recipe_verdict`] decides: only a pass on the
//! recipe's own (or tightened) limits passes, or on limits the step names in
//! `loosen`.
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
        })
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
            while let Some(frame) = ws.next().await {
                let frame = frame.map_err(|e| format!("{method}: the connection failed: {e}"))?;
                let Message::Text(text) = frame else { continue };
                let Ok(m) = serde_json::from_str::<Value>(&text) else {
                    continue;
                };
                if m["type"] == "response" && m["id"] == 1 {
                    let _ = ws.close(None).await;
                    return Ok(match m.get("error") {
                        Some(e) => Reply::Error(e.clone()),
                        None => Reply::Result(m["result"].clone()),
                    });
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
                    ASK_TIMEOUT,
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
            let run = run.ok_or("the step names no run folder")?;
            let mut params = json!({"id": step.name, "version": step.version, "run": run,
                                    "inputs": inputs, "parameters": step.parameters});
            if let Some(d) = &step.digest {
                params["digest"] = json!(d);
            }
            match self.ask("recipe.run", params, RUN_TIMEOUT).await? {
                Reply::Error(e) => Err(format!("recipe.run was refused: {}", said(&e))),
                Reply::Result(v) => Ok(match judge_recipe_verdict(step, &v) {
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
                }),
            }
        })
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
}
