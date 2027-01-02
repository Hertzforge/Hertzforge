//! The `model_finder.*` methods (schema/PROTOCOL.md, "Model Finder"): configure and its
//! check, what a person alone changes (the ceiling and the protections), arm, start, the
//! release of a hold, stop and abort, the state, the log and the spectra, and the run's
//! `model_finder.status` and `model_finder.log` events.
//!
//! Every verb that could put a drive on goes through `Inner::finder_cleared`: the gate
//! ([`model_finder::simulator_only`]) first, then the ceiling a person typed for the article
//! ([`ceiling::rule`]).

use super::stored_model_methods::signed;
use super::{Conn, Service};
use crate::laws;
use crate::model_finder::ceiling::{self, For, Given, Typed};
use crate::model_finder::config::{self, Change, Overrides, Protection, Ready, WireFinder};
use crate::model_finder::run::{
    configured_view, refuse, state_json, wrong_state, ArmContext, Configured, FinderRun,
    FinderView, Release, OPERATOR_STOP,
};
use crate::model_finder::{self, view, Cleared};
use crate::protocol::{self, ErrorCode, MethodError};
use crate::pulse::rails::{now_unix, Shared};
use crate::station;
use crate::stored_model::{no_place, row_of, Signed};
use crate::table::{self, Item, Report};
use hertzforge_article_model::header::Role;
use hertzforge_channel_table::ChannelTable;
use hertzforge_module_abi::StationClass;
use hertzforge_random_laws::CatalogEntry;
use serde_json::{json, Map, Value};
use std::sync::Arc;
use std::time::Duration;

fn not_configured() -> MethodError {
    refuse(
        "not_configured",
        "The Model Finder is not configured; configure a run first.",
    )
}

/// How long the shutdown waits for the controlled stop before it aborts: a step in
/// flight is one frame's drive or the work between two bursts.
pub(super) const PATIENCE: Duration = Duration::from_secs(10);

/// The most levels one `model_finder.frf_matrix` may ask for.
const MOST_LEVELS: usize = 256;

/// A configuration on the table and the station as they are now.
struct Checked {
    wire: WireFinder,
    ready: Option<Ready>,
    report: Report,
    table: ChannelTable,
    class: StationClass,
    /// The class the ceiling's rule sees.
    held_as: StationClass,
}

impl Checked {
    /// The check a caller is answered.
    fn json(&self) -> Value {
        let gate = model_finder::simulator_only(self.class).err();
        json!({
            "ok": self.report.errors.is_empty(),
            "errors": self.report.errors.iter().map(Item::to_json).collect::<Vec<_>>(),
            "warnings": self.report.warnings.iter().map(Item::to_json).collect::<Vec<_>>(),
            "runs_here": {"allowed": gate.is_none(),
                          "reason": gate.as_ref().and_then(|e| e.reason),
                          "message": gate.as_ref().map(|e| e.message.as_str())},
            "plan": self.ready.as_ref().map(|r| view::plan_json(&self.wire, r, &self.table)),
        })
    }

    fn configured(self, overrides: Overrides) -> Result<Configured, MethodError> {
        let check = self.json();
        let class = self.class;
        let Some(ready) = self.ready.filter(|_| self.report.errors.is_empty()) else {
            return Err(crate::playback::config::config_invalid(
                &self.report,
                Some(&check),
            ));
        };
        Ok(Configured {
            wire: self.wire,
            ready,
            overrides,
            check,
            table: self.table,
            source: station::source_of(class),
            class: station::class_name(class),
            needs_ceiling: ceiling::needed(self.held_as),
        })
    }
}

/// The person's reason of a call: never blank.
fn reason_param(params: &Map<String, Value>) -> Result<String, MethodError> {
    let words = params.get("reason").and_then(Value::as_str).map(str::trim);
    match words.filter(|w| !w.is_empty()) {
        Some(w) => Ok(w.to_owned()),
        None => Err(MethodError::bad_params(
            "reason",
            "Give the reason; it is kept in the record.",
        )),
    }
}

impl super::Inner {
    /// The gate a verb that drives goes through first, whatever else is set.
    fn finder_gate(&self) -> Result<Cleared, MethodError> {
        #[cfg(test)]
        if let Some(cleared) = self.model_finder_cleared {
            return Ok(cleared);
        }
        model_finder::simulator_only(self.stations.class())
    }

    /// The selected station's class, as the ceiling's rule sees it.
    fn finder_class(&self) -> StationClass {
        #[cfg(test)]
        if let Some(class) = self.model_finder_stands_in {
            return class;
        }
        self.stations.class()
    }

    /// The run a verb that drives may go on with, on the station as it is now.
    fn finder_cleared(
        &self,
        conn: &Conn,
        verb: &str,
        state: &str,
    ) -> Result<(Arc<FinderRun>, Cleared), MethodError> {
        self.session.require_controller(conn.id)?;
        let cleared = self.finder_gate()?;
        let run = Service::finder_in(self, conn, verb, state)?;
        run.ceiling_rule(self.finder_class(), &self.table.table)?;
        Ok((run, cleared))
    }
}

impl Service {
    async fn finder_check(
        &self,
        config: &Value,
        overrides: &Overrides,
    ) -> Result<Checked, MethodError> {
        let (plant, table, kind, class, held_as, mut report) = {
            let inner = self.inner.lock().await;
            (
                inner.stations.given_plant().cloned(),
                inner.table.looked_at(),
                inner.stations.selected().kind(),
                inner.stations.class(),
                inner.finder_class(),
                table::validate(&inner.table.looked_at(), &inner.ctx()),
            )
        };
        let (raw, over) = (config.clone(), overrides.clone());
        let (wire, ready, found, table) = self
            .with_catalog(move |cat| {
                let lookup = |id: &str| cat.entry(id).map(|e| laws::law_info(&e));
                let (wire, mut found) = config::parse(&raw, &table, kind, &lookup)?;
                let mut ready = None;
                if found.errors.is_empty() {
                    let info = wire.law.as_ref().and_then(|(id, _)| lookup(id));
                    let choice = config::choice_of(&wire, info.as_ref());
                    match config::ready(&wire, &over, &table, choice) {
                        Ok(r) => ready = Some(r),
                        Err(e) => found.errors.extend(e),
                    }
                }
                Ok((wire, ready, found, table))
            })
            .await?;
        report.extend(found);
        // The simulator plays the structure its station holds, or one of its own of the
        // table's size: a table it cannot play is said now, as the arm would refuse it.
        if class == StationClass::HertzforgeSim {
            let (inputs, drives) = crate::mimo::adapter::sim_size(&table);
            let fs = wire.first().estimation.fs_hz;
            // A table with no gauge or no drive has an error of its own.
            let refusal = (plant.is_some() || (inputs > 0 && drives > 0))
                .then(|| model_finder::sim_station(plant.as_deref(), fs, &table).err())
                .flatten();
            if let Some(e) = refusal {
                report
                    .errors
                    .push(Item::field("plant_unknown", "config.channels", e.message));
            }
        }
        if let Some(r) = &ready {
            report.warnings.extend(
                r.plan
                    .warnings
                    .iter()
                    .map(|w| Item::field("plan_note", "config", config::sentence(w))),
            );
            // The run would store a model that no test's channels are found in.
            let c = &r.finder;
            let drives = c.drives.iter().map(|d| (d.channel_index, Role::Drive));
            let rows: Vec<_> = (c.controls.iter().map(|&x| (x, Role::Control)))
                .chain(c.limits.iter().map(|x| (x.channel_index, Role::Limit)))
                .chain(drives)
                .filter_map(|(channel, role)| {
                    let row = table.channels.iter().find(|x| x.index == channel);
                    row.map(|x| row_of(x, role))
                })
                .collect();
            if let Some(words) = no_place(&rows) {
                report.warnings.push(Item::field(
                    "plan_note",
                    "config.channels",
                    config::sentence(&format!(
                        "no test can start from the model this run stores: {words}"
                    )),
                ));
            }
        }
        Ok(Checked {
            wire,
            ready: ready.filter(|_| report.errors.is_empty()),
            report,
            table,
            class,
            held_as,
        })
    }

    pub(super) async fn model_finder_configure(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["config", "dry_run"])?;
        let config = params
            .get("config")
            .filter(|c| c.is_object())
            .ok_or_else(|| {
                MethodError::bad_params("config", "Configuring needs a Model Finder configuration.")
            })?;
        let dry_run = protocol::param_bool(params, "dry_run")?.unwrap_or(false);
        let c = self.finder_check(config, &Overrides::default()).await?;
        if dry_run {
            return Ok(json!({"check": c.json()}));
        }
        let by = self.sender(conn).await;
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        inner.run_active()?;
        inner.no_simulation()?;
        let c = c.configured(Overrides::default())?;
        // A configuration starts from its own ceiling, so a person's lower one would go
        // with it: that is not an agent's to do.
        if conn.agent.is_none() {
            inner.model_finder_ceiling = None;
        } else if let Some(percent) = inner.model_finder_ceiling {
            if c.wire.levels.ceiling_percent > percent {
                return Err(refuse(
                    "protected_setting",
                    format!(
                        "A person set the ceiling to {percent} percent; this configuration \
                         would raise it."
                    ),
                )
                .with_detail(json!({"fields": ["levels.ceiling_percent"]})));
            }
        }
        // Each limit the configuration before had and this one has not, with those taken out
        // since a run was last armed: the record of the run says who did it.
        let mut limits_out = Vec::new();
        if let Some(r) = &inner.model_finder {
            if r.view().json["record"].is_null() {
                limits_out.clone_from(&r.limits_out);
            }
            limits_out.extend(r.wire.limits().into_iter().map(|g| (g, by.clone())));
        }
        let kept = c.wire.limits();
        limits_out.retain(|(g, _)| !kept.contains(g));
        inner.model_finder_runs += 1;
        let id = format!("model-finder-{:04}", inner.model_finder_runs);
        let first = configured_view(&id, &c);
        let shared = Arc::new(Shared::new(first.clone(), self.model_finder_notify.clone()));
        shared.add_log(
            "state",
            format!("configured \"{}\" on {}", c.wire.title, c.class),
        );
        for (g, by) in &limits_out {
            shared.add_log_data(
                "operator",
                format!("the response limit on gauge {g} was taken out by {by}"),
                Some(json!({"action": "limit_removed", "channel": g, "by": by})),
            );
        }
        let mut run = FinderRun::new(id, shared, c);
        run.limits_out = limits_out;
        let run = Arc::new(run);
        inner.model_finder = Some(run.clone());
        run.shared.publish(&run.id, first);
        Ok(json!({"state": state_json(Some(&run.view())), "check": run.check}))
    }

    pub(super) async fn model_finder_validate(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["config"])?;
        let (config, overrides) = match params.get("config").filter(|c| !c.is_null()) {
            Some(c) => (c.clone(), Overrides::default()),
            None => {
                let inner = self.inner.lock().await;
                let run = inner.model_finder.as_ref().ok_or_else(not_configured)?;
                (run.wire.raw.clone(), run.overrides.clone())
            }
        };
        let c = self.finder_check(&config, &overrides).await?;
        Ok(json!({"check": c.json()}))
    }

    pub(super) async fn model_finder_config(&self) -> Value {
        match &self.inner.lock().await.model_finder {
            None => json!({"run_id": null, "config": null, "check": null}),
            Some(r) => json!({"run_id": r.id, "config": r.wire.raw, "check": r.check}),
        }
    }

    /// The configured run, for a call that changes or arms it.
    fn finder_in(
        inner: &super::Inner,
        conn: &Conn,
        verb: &str,
        state: &str,
    ) -> Result<Arc<FinderRun>, MethodError> {
        inner.session.require_controller(conn.id)?;
        let run = inner.model_finder.clone().ok_or_else(not_configured)?;
        let now = run.view().state;
        if now != state {
            return Err(wrong_state(verb, now));
        }
        Ok(run)
    }

    /// Put `overrides` on the configured run: its plan and check made again, its id and
    /// its log kept.
    async fn finder_change(
        &self,
        conn: &Conn,
        verb: &'static str,
        make: impl FnOnce(&FinderRun, &mut Overrides, Change) -> (String, Value),
        reason: String,
        signed: Option<&Signed>,
    ) -> Result<Value, MethodError> {
        let run = {
            let inner = self.inner.lock().await;
            Self::finder_in(&inner, conn, verb, "configured")?
        };
        let by = match signed {
            Some(s) => s.to_string(),
            None => self.sender(conn).await,
        };
        let mut overrides = run.overrides.clone();
        let change = Change {
            by: by.clone(),
            reason,
            at_unix: now_unix(),
        };
        let (words, mut data) = make(&run, &mut overrides, change.clone());
        let c = self
            .finder_check(&run.wire.raw, &overrides)
            .await?
            .configured(overrides)?;
        let mut inner = self.inner.lock().await;
        // Nothing else changed it meanwhile.
        let now = Self::finder_in(&inner, conn, verb, "configured")?;
        if !Arc::ptr_eq(&now, &run) {
            return Err(refuse(
                "wrong_state",
                "The run was configured again meanwhile; look at it and set this again.",
            ));
        }
        let first = configured_view(&run.id, &c);
        run.shared
            .add_log_data("operator", format!("{words} by {by}: {}", change.reason), {
                data["by"] = Value::from(signed.map_or(by, |s| s.name.clone()));
                if let Some(s) = signed {
                    data["seat"] = Value::from(s.seat.as_str());
                }
                data["reason"] = Value::from(change.reason);
                Some(data)
            });
        let mut next = FinderRun::new(run.id.clone(), run.shared.clone(), c);
        next.limits_out.clone_from(&run.limits_out);
        let next = Arc::new(next);
        inner.model_finder = Some(next.clone());
        if verb == "set_ceiling" {
            inner.model_finder_ceiling = next.overrides.ceiling.as_ref().map(|(p, _)| *p);
        }
        next.shared.publish(&next.id, first);
        Ok(json!({"state": state_json(Some(&next.view())), "check": next.check}))
    }

    pub(super) async fn model_finder_set_ceiling(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["ceiling_percent", "reason", "operator"])?;
        let percent = params
            .get("ceiling_percent")
            .and_then(Value::as_f64)
            .filter(|p| *p > 0.0 && *p <= 100.0)
            .ok_or_else(|| {
                MethodError::bad_params(
                    "ceiling_percent",
                    "The ceiling is above 0 and at most 100 percent of the highest test.",
                )
            })?;
        let reason = reason_param(params)?;
        // With a name it is a ceiling typed for the article. Without one it is the plan's alone,
        // and no station but the simulator is armed on it.
        let given = match params.get("operator").filter(|o| !o.is_null()) {
            Some(_) => Some(Given {
                percent,
                by: signed(params, self.sender(conn).await)?,
                reason: reason.clone(),
            }),
            None => None,
        };
        if let Some(given) = &given {
            let run = {
                let inner = self.inner.lock().await;
                inner.session.require_controller(conn.id)?;
                inner.model_finder.clone().ok_or_else(not_configured)?
            };
            if run.overrides.typed.is_some() && run.view().is_live() {
                let given = given.clone();
                let check = run.check.clone();
                let state = self
                    .finder_call(run, move |r| r.type_ceiling(given))
                    .await?;
                return Ok(json!({"state": state, "check": check}));
            }
        }
        let by = given.as_ref().map(|g| g.by.clone());
        self.finder_change(
            conn,
            "set_ceiling",
            move |run, o, c| {
                o.ceiling = Some((percent, c));
                o.typed = given.map(|given| Typed {
                    on: For::of(&run.wire, &run.table),
                    given,
                });
                (
                    format!("ceiling set to {percent} percent"),
                    json!({"action": "set_ceiling", "ceiling_percent": percent}),
                )
            },
            reason,
            by.as_ref(),
        )
        .await
    }

    pub(super) async fn model_finder_set_protection(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["protection", "on", "reason"])?;
        let p = params
            .get("protection")
            .and_then(Value::as_str)
            .and_then(Protection::from_name)
            .ok_or_else(|| {
                MethodError::bad_params(
                    "protection",
                    "A protection is measured_limit, widened_dips or neighbor_bound.",
                )
            })?;
        let on = protocol::param_bool(params, "on")?
            .ok_or_else(|| MethodError::bad_params("on", "\"on\" is true or false."))?;
        let reason = reason_param(params)?;
        self.finder_change(
            conn,
            "set_protection",
            move |_, o, c| {
                o.protections[p as usize] = Some((on, c));
                (
                    format!(
                        "protection \"{}\" turned {}",
                        p.label(),
                        if on { "on" } else { "off" }
                    ),
                    json!({"action": "set_protection", "protection": p.name(), "on": on}),
                )
            },
            reason,
            None,
        )
        .await
    }

    pub(super) async fn model_finder_arm(&self, conn: &Conn) -> Result<Value, MethodError> {
        let (run, ctx) = self.finder_arm_context(conn).await?;
        self.finder_call(run, move |r| r.arm(ctx)).await
    }

    /// `model_finder.survey_again`: a person's word to look once more at an article that did
    /// not match at the end of its run.
    pub(super) async fn model_finder_survey_again(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["operator"])?;
        let by = signed(params, self.sender(conn).await)?;
        let (run, ctx) = self.finder_context(conn, "survey_again").await?;
        self.finder_call(run, move |r| r.survey_again(ctx, by))
            .await
    }

    /// The configured run, taken to be armed, and what it needs for that. A caller that
    /// runs Model Finder as a step gives both to [`model_finder::caller::find_model`].
    pub(super) async fn finder_arm_context(
        &self,
        conn: &Conn,
    ) -> Result<(Arc<FinderRun>, ArmContext), MethodError> {
        self.finder_context(conn, "arm").await
    }

    /// What `verb`, `arm` or `survey_again`, needs to open the station, with the run marked
    /// as starting.
    async fn finder_context(
        &self,
        conn: &Conn,
        verb: &'static str,
    ) -> Result<(Arc<FinderRun>, ArmContext), MethodError> {
        let again = verb == "survey_again";
        let from = if again { "finished" } else { "configured" };
        let run = {
            let inner = self.inner.lock().await;
            inner.finder_cleared(conn, verb, from)?.0
        };
        // A law file is resolved before the run is taken, off the service's lock. A survey
        // is not shaped by a law.
        let (factory, law, law_entry) = match again {
            true => (None, None, None),
            false => self.finder_law(&run).await?,
        };
        let by = self.sender(conn).await;
        let ctx = {
            let inner = self.inner.lock().await;
            // The station and the run as they are now, in one look with the arm.
            let (now, cleared) = inner.finder_cleared(conn, verb, from)?;
            if !Arc::ptr_eq(&now, &run) {
                return Err(refuse(
                    "wrong_state",
                    "The run was configured again meanwhile; look at it and arm again.",
                ));
            }
            if again && !run.may_survey_again() {
                return Err(refuse(
                    "nothing_to_survey",
                    "There is nothing to survey again: this run has no closing survey, or its \
                     article matches the opening one.",
                ));
            }
            inner.run_active()?;
            inner.no_simulation()?;
            inner.table.arm_gate()?;
            let tbl = inner.table.table.clone();
            let mut report = table::validate(&tbl, &inner.ctx());
            if !report.errors.is_empty() {
                return Err(super::table_invalid(
                    &report,
                    "on this station, so the run cannot arm",
                ));
            }
            if tbl != run.table {
                report.errors.push(Item::field(
                    "table_changed",
                    "config",
                    if again {
                        "The channel table has changed since the run, so a survey now cannot be \
                         compared with its opening one."
                    } else {
                        "The channel table has changed since the run was configured; configure it \
                         again."
                    },
                ));
                return Err(crate::playback::config::config_invalid(&report, None));
            }
            if again {
                run.mark_again();
            } else {
                run.mark_starting();
            }
            ArmContext {
                cleared,
                class: inner.finder_class(),
                selection: inner.stations.selected().clone(),
                scanner: self.opts.scanner.clone(),
                bind: self.opts.bind.clone(),
                table: tbl,
                plant: inner.stations.given_plant().cloned(),
                data_root: self.opts.data_root.clone(),
                records_root: self.opts.records_root(),
                revision: inner.table.revision,
                devices: inner.stations.devices().to_vec(),
                record: self.opts.record.clone(),
                sim_speed: self.sim_speed(),
                factory,
                law,
                law_entry,
                by,
            }
        };
        Ok((run, ctx))
    }

    /// The run's law as it is played: a factory for one that is not built in, and the
    /// record of it.
    #[allow(clippy::type_complexity)]
    async fn finder_law(
        &self,
        run: &FinderRun,
    ) -> Result<
        (
            Option<Arc<dyn hertzforge_random_laws::MimoLawFactory>>,
            Option<(Value, Option<crate::record::LawFile>)>,
            Option<CatalogEntry>,
        ),
        MethodError,
    > {
        let Some((id, params)) = run.wire.law.clone() else {
            return Ok((None, None, None));
        };
        let controls = run.facts.controls;
        let refused = |e: String| refuse("arm_refused", format!("The law could not be used: {e}."));
        self.with_catalog(move |cat| {
            let entry = cat.entry(&id);
            let info = entry.as_ref().map(laws::law_info);
            let (_, factory, file) =
                crate::mimo::adapter::law_in(cat, &id, &params, controls).map_err(refused)?;
            let bytes = match &file {
                None => None,
                Some(p) => Some((
                    format!("{id}.wasm"),
                    std::fs::read(p).map_err(|e| refused(format!("{}: {e}", p.display())))?,
                )),
            };
            let sha = info.as_ref().map(|i| i.sha256.as_str()).unwrap_or("");
            let record = json!({
                "id": id, "name": info.as_ref().map(|i| i.name.as_str()),
                "version": info.as_ref().map(|i| i.version.as_str()),
                "sha256": Some(sha).filter(|s| !s.is_empty()),
                "builtin": factory.is_none(), "params": params,
                "file": bytes.as_ref().map(|b| b.0.as_str()),
            });
            Ok((factory, Some((record, bytes)), entry))
        })
        .await
    }

    /// `model_finder.start`.
    pub(super) async fn model_finder_start(&self, conn: &Conn) -> Result<Value, MethodError> {
        let run = {
            let inner = self.inner.lock().await;
            inner.finder_cleared(conn, "start", "armed")?.0
        };
        let by = self.sender(conn).await;
        self.finder_call(run, move |r| r.start(by)).await
    }

    /// `model_finder.release`: a person's word at a hold.
    pub(super) async fn model_finder_release(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["action", "reason", "operator"])?;
        let action = match params.get("action").and_then(Value::as_str) {
            Some("continue") => Release::Continue,
            Some("end_climb") => Release::EndClimb,
            _ => {
                return Err(MethodError::bad_params(
                    "action",
                    "A hold is released with continue or end_climb.",
                ))
            }
        };
        let reason = reason_param(params)?;
        let run = {
            let inner = self.inner.lock().await;
            inner.finder_cleared(conn, "release", "held")?.0
        };
        let by = signed(params, self.sender(conn).await)?;
        self.finder_call(run, move |r| r.release(action, reason, by))
            .await
    }

    async fn finder_call(
        &self,
        run: Arc<FinderRun>,
        call: impl FnOnce(&Arc<FinderRun>) -> Result<(), MethodError> + Send + 'static,
    ) -> Result<Value, MethodError> {
        let r = run.clone();
        tokio::task::spawn_blocking(move || call(&r))
            .await
            .map_err(|e| MethodError::internal(format!("the call failed: {e}")))??;
        Ok(state_json(Some(&run.view())))
    }

    /// `model_finder.stop` and `model_finder.abort`: open to every connection.
    pub(super) async fn model_finder_end(
        &self,
        conn: &Conn,
        abort: bool,
    ) -> Result<Value, MethodError> {
        let (run, by) = {
            let inner = self.inner.lock().await;
            let Some(run) = inner.model_finder.clone() else {
                return Ok(state_json(None));
            };
            (run, inner.session.client_name(conn.id, &conn.peer))
        };
        if run.view().is_live() {
            run.end(if abort { "aborted" } else { OPERATOR_STOP }, &by);
        }
        Ok(state_json(Some(&run.view())))
    }

    pub(super) async fn model_finder_reset(&self, conn: &Conn) -> Result<Value, MethodError> {
        let raw = {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            let run = inner.model_finder.clone().ok_or_else(not_configured)?;
            inner.run_active()?;
            run.wire.raw.clone()
        };
        let mut params = Map::new();
        params.insert("config".into(), raw);
        let r = self.model_finder_configure(conn, &params).await?;
        Ok(r["state"].clone())
    }

    pub(super) async fn model_finder_clear(&self, conn: &Conn) -> Result<Value, MethodError> {
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        if inner.model_finder_live() {
            inner.run_active()?;
        }
        inner.model_finder = None;
        if conn.agent.is_none() {
            inner.model_finder_ceiling = None;
        }
        let state = state_json(None);
        self.emit("model_finder.status", state.clone());
        Ok(state)
    }

    pub(super) async fn model_finder_status_now(&self) -> Value {
        let run = self.inner.lock().await.model_finder.clone();
        state_json(run.map(|r| r.view()).as_deref())
    }

    pub(super) async fn model_finder_log(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let since = match params.get("since") {
            None | Some(Value::Null) => 0,
            Some(v) => v
                .as_u64()
                .ok_or_else(|| MethodError::bad_params("since", "\"since\" is a count"))?,
        };
        let run = self.inner.lock().await.model_finder.clone();
        let (entries, next) = run.map_or((Vec::new(), 0), |r| r.shared.log_since(since));
        Ok(
            json!({"entries": entries.iter().map(|e| e.to_json()).collect::<Vec<_>>(),
                  "next": next}),
        )
    }

    /// `model_finder.frf`, `model_finder.burst` and `model_finder.live`.
    pub(super) async fn model_finder_spectra(
        &self,
        method: &str,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(
            params,
            match method {
                "burst" => &["burst", "gauge"],
                "live" => &["gauge"],
                _ => &["gauge", "drive"],
            },
        )?;
        let number = |k: &str| {
            params.get(k).and_then(Value::as_u64).ok_or_else(|| {
                MethodError::bad_params(k, format!("\"{k}\" is a whole number from 0."))
            })
        };
        let run = self.inner.lock().await.model_finder.clone();
        let run = run.ok_or_else(not_configured)?;
        let place = |k: &str, list: Vec<u32>| {
            let c = number(k)?;
            list.iter().position(|x| u64::from(*x) == c).ok_or_else(|| {
                refuse(
                    "no_such_channel",
                    format!("Channel {c} is not a {k} of this run."),
                )
            })
        };
        let f = &run.facts;
        let gauge = place("gauge", f.gauges.iter().map(|g| g.0).collect())?;
        let mut out = if method == "live" {
            run.live(gauge)
        } else if method == "burst" {
            let n = number("burst")?;
            run.burst(n, gauge).ok_or_else(|| {
                refuse(
                    "no_such_burst",
                    format!("No burst {n} has ended in this run."),
                )
            })?
        } else {
            let drive = place("drive", f.drives.iter().map(|d| d.0).collect())?;
            run.frf(gauge, drive)
                .ok_or_else(|| refuse("nothing_measured", "No survey is done yet."))?
        };
        out["run_id"] = Value::from(run.id.as_str());
        Ok(out)
    }

    /// `model_finder.frf_matrix`.
    pub(super) async fn model_finder_frf_matrix(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        MethodError::only_params(params, &["levels"])?;
        let only = match params.get("levels").filter(|l| !l.is_null()) {
            None => None,
            Some(l) => {
                let list = l
                    .as_array()
                    .filter(|l| (1..=MOST_LEVELS).contains(&l.len()));
                let list = list.and_then(|l| l.iter().map(Value::as_u64).collect());
                Some(list.ok_or_else(|| {
                    MethodError::bad_params(
                        "levels",
                        format!("\"levels\" lists 1 to {MOST_LEVELS} levels by number, from 0."),
                    )
                })?)
            }
        };
        let run = self.inner.lock().await.model_finder.clone();
        let run = run.ok_or_else(not_configured)?;
        let only: Option<Vec<u64>> = only;
        let mut out = run
            .frf_matrix(only.as_deref())
            .ok_or_else(|| refuse("nothing_measured", "No survey is done yet."))?
            .map_err(|k| {
                refuse(
                    "no_such_level",
                    format!("No level {k} is measured in this run."),
                )
            })?;
        out["run_id"] = Value::from(run.id.as_str());
        Ok(out)
    }

    /// A run published `v`: `model_finder.status`, and its new log entries.
    pub(super) async fn model_finder_changed(&self, run_id: &str, v: &FinderView) {
        let mut inner = self.inner.lock().await;
        let Some(run) = inner.model_finder.clone().filter(|r| r.id == run_id) else {
            return;
        };
        self.emit("model_finder.status", state_json(Some(v)));
        let since = match &inner.model_finder_log_sent {
            (id, n) if *id == run.id => *n,
            _ => 0,
        };
        let (entries, next) = run.shared.log_since(since);
        inner.model_finder_log_sent = (run.id.clone(), next);
        if !entries.is_empty() {
            self.emit(
                "model_finder.log",
                json!({"run_id": run.id,
                       "entries": entries.iter().map(|e| e.to_json()).collect::<Vec<_>>()}),
            );
        }
    }
}

impl super::Inner {
    fn no_simulation(&self) -> Result<(), MethodError> {
        if self.sim_running() {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "run_active",
                "A simulation is running; stop it first.",
            ));
        }
        Ok(())
    }
}

#[cfg(test)]
impl Service {
    /// Have the simulator stand in for hardware of `class` behind the gate, for the tests of
    /// what the ceiling's rule asks there. The gate itself still sees the simulator.
    pub(crate) async fn stand_in_for(&self, class: StationClass) {
        self.inner.lock().await.model_finder_stands_in = Some(class);
    }

    /// Go on as if the gate were open for the emulated station that is selected, for the
    /// tests of the hardware path. One that is not emulated fails the test.
    pub(crate) async fn clear_emulated(&self) {
        let mut inner = self.inner.lock().await;
        inner.model_finder_cleared = Some(Cleared::emulated(inner.stations.class()));
    }

    /// Go on with what the gate gave for another station.
    pub(crate) async fn clear_with(&self, cleared: Cleared) {
        self.inner.lock().await.model_finder_cleared = Some(cleared);
    }

    /// The run as it is configured.
    pub(crate) async fn finder_run(&self) -> Arc<FinderRun> {
        self.inner.lock().await.model_finder.clone().unwrap()
    }
}
