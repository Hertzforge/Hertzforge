//! What anybody may read of a series beyond its status (docs/series.md, "What an Agent May
//! Do"): the series whole, each stop it has made with what was proposed and how it was
//! released, and each test's issued reference beside its tailored one.

use super::rules::Rule;
use super::runner::Runner;
use super::signing::series_digest;
use super::tailored::Curve;
use serde_json::{json, Value};

impl Runner {
    /// Every stop so far, in order, worked out of the record.
    pub fn stops(&self) -> Vec<Value> {
        let mut out: Vec<Value> = Vec::new();
        for d in self.decisions() {
            let stopping = Rule::ALL
                .iter()
                .find(|r| r.name() == d.rule && !r.choices().is_empty());
            if let Some(rule) = stopping {
                out.push(json!({
                    "seq": d.seq, "at_unix": d.at_unix, "rule": d.rule, "step": d.step,
                    "kind": d.kind, "test": d.test, "did": d.did, "saw": d.saw,
                    "choices": rule.choices(), "proposals": [], "release": null,
                }));
                continue;
            }
            let Some(stop) = out.last_mut().filter(|s| s["release"].is_null()) else {
                continue;
            };
            match d.rule.as_str() {
                "proposed" => {
                    let one = json!({"seq": d.seq, "by": d.by.name(), "at_unix": d.at_unix,
                                     "choice": d.saw["choice"], "reason": d.reason,
                                     "put_aside_by": null});
                    if let Some(all) = stop["proposals"].as_array_mut() {
                        all.push(one);
                    }
                }
                "put_aside" => {
                    let made = stop["proposals"]
                        .as_array_mut()
                        .and_then(|all| all.iter_mut().find(|p| p["seq"] == d.saw["proposal"]));
                    if let Some(p) = made {
                        p["put_aside_by"] = json!(d.by.name());
                    }
                }
                "released" => {
                    stop["release"] = json!({
                        "seq": d.seq, "at_unix": d.at_unix, "choice": d.saw["choice"],
                        "by": d.by.name(), "seat": d.seat, "reason": d.reason,
                        "proposal": d.saw["proposal"],
                    });
                }
                _ => {}
            }
        }
        out
    }

    /// The series whole: what was signed, by whom, each test as it is kept, and its stops.
    pub fn read_whole(&self) -> Value {
        let tests: Vec<Value> = self
            .given()
            .tests
            .iter()
            .enumerate()
            .map(|(i, t)| {
                let kept = self.kept(i);
                let tailored = kept.map(|k| &k.tailored);
                json!({
                    "name": t.name, "module": t.module, "start_mode": t.start_mode.name(),
                    "revision": tailored.map(|t| &t.revision),
                    "model": tailored.map(|t| &t.model_hash),
                    "level": tailored.map(|t| t.level),
                    "changes": tailored.map(|t| &t.changes),
                    "outside": kept.map(|k| &k.outside),
                    "accepted_by": kept.and_then(|k| k.accepted_by.as_ref()),
                })
            })
            .collect();
        let signatures: Vec<Value> = self
            .signatures()
            .iter()
            .map(|s| {
                json!({"phase": s.phase, "by": s.by, "seat": s.seat, "at_unix": s.at_unix,
                       "digest": s.digest, "void": s.void})
            })
            .collect();
        json!({
            "digest": series_digest(self.given()),
            "given": self.given().raw,
            "terms": self.given().terms(),
            "signatures": signatures,
            "model": self.model_report(),
            "tests": tests,
            "stops": self.stops(),
        })
    }

    /// Test `test`'s issued reference and the tailored one, gauge by gauge. The tailored one
    /// is what the control service read out of the revision it was asked to predict, so it
    /// is the one the rules judged; none is given before that.
    pub fn curves(&self, test: &str) -> Option<Value> {
        let i = self.given().tests.iter().position(|t| t.name == test)?;
        let t = &self.given().tests[i];
        let kept = self.kept(i);
        let digest = kept.map(|k| crate::approvals::digest(&t.module, &k.tailored.setup));
        let read: Vec<Curve> = digest
            .and_then(|digest| {
                self.decisions().iter().rev().find_map(|d| {
                    let p = &d.saw["prediction"];
                    (d.test.as_deref() == Some(test) && p["setup_digest"] == digest.as_str())
                        .then(|| serde_json::from_value(p["reference"].clone()).ok())?
                })
            })
            .unwrap_or_default();
        let gauges: Vec<Value> = t
            .issued
            .iter()
            .map(|issued| {
                let tailored = read.iter().find(|c| c.gauge == issued.gauge);
                json!({"gauge": issued.gauge, "frequency_hz": issued.frequency_hz,
                       "issued": issued.psd, "tailored": tailored.map(|c| &c.psd)})
            })
            .collect();
        Some(
            json!({"test": test, "revision": kept.map(|k| &k.tailored.revision),
                    "changes": kept.map(|k| &k.tailored.changes), "gauges": gauges}),
        )
    }
}
