//! `mimo_twr.*` (schema/PROTOCOL.md, "MIMO TWR"): configure, the reference
//! set store, arm and run on the transient-run rails, the hold's answers, the
//! manual ladder, stop and abort, the views and the law check.

use super::{Conn, Feed, Out, Service, DATA_SLACK, DISPLAY_PERIOD, LIVE_TICK};
use crate::codec::{self, Arrays};
use crate::mimo_twr::config::{self, Derived, WireMt};
use crate::mimo_twr::reference::{self, ReadSet};
use crate::mimo_twr::run::{self as trun, ArmContext, Cmd, LevelMove, RunPlan};
use crate::mimo_twr::subscribe::{self, DataContext, Subscription};
use crate::mimo_twr::view::{self, MtState, MtView, Plays};
use crate::mimo_twr::{MtRun, RunData};
use crate::protocol::{self, ErrorCode, MethodError};
use crate::pulse::rails::{Jobs, Shared};
use crate::shock::view::StationRef;
use crate::station::{self, Selection, StationPlan};
use crate::table;
use hertzforge_mimo_twr::{ChannelRole, HoldAnswer, LadderMode};
use serde_json::{json, Map, Value};
use std::sync::Arc;
use std::time::{Duration, Instant};

const ARM_WAIT: Duration = Duration::from_secs(120);

/// One connection's MIMO TWR display: its subscription and when it was last
/// sent a frame.
pub struct MtDisplay {
    sub: Arc<Subscription>,
    last: Option<Instant>,
}

/// How long to wait for the run thread to answer: a few records and a margin.
fn wait_for(run: &MtRun) -> Duration {
    let record_s = run.derived_full.record_len as f64 / run.derived_full.fs_hz.max(1.0);
    Duration::from_secs_f64(30.0 + 4.0 * record_s + run.derived_full.identification_s)
}

fn not_configured() -> MethodError {
    MethodError::named(
        ErrorCode::Refused,
        "not_configured",
        "MIMO TWR is not configured; configure a test first.",
    )
}

fn mode_name(m: LadderMode) -> &'static str {
    match m {
        LadderMode::Auto => "auto",
        LadderMode::Manual => "manual",
    }
}

/// The checked configuration: the parsed form, the report, the derived values
/// and the stored set it names.
type Checked = (WireMt, table::Report, Option<Derived>, Option<Arc<ReadSet>>);

impl Service {
    pub(super) fn mimo_twr_displays(
        &self,
    ) -> std::sync::MutexGuard<'_, std::collections::HashMap<u64, MtDisplay>> {
        match self.mimo_twr_displays.lock() {
            Ok(d) => d,
            Err(p) => p.into_inner(),
        }
    }

    /// `mimo_twr.subscribe`: replace `conn`'s subscription, and send it the
    /// run's latest data at once when the run has streamed.
    pub(super) async fn mimo_twr_subscribe(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let sub = subscribe::parse(params)?.map(Arc::new);
        let result = subscribe::result_json(sub.as_deref());
        match &sub {
            None => {
                self.mimo_twr_displays().remove(&conn.id);
            }
            Some(sub) => {
                self.mimo_twr_displays().insert(
                    conn.id,
                    MtDisplay {
                        sub: sub.clone(),
                        last: None,
                    },
                );
                let run = self.inner.lock().await.mimo_twr.clone();
                if let Some(run) = run.filter(|r| r.view().streaming) {
                    self.emit_mimo_twr_data(conn.id, &run, sub);
                    if let Some(d) = self.mimo_twr_displays().get_mut(&conn.id) {
                        d.last = Some(Instant::now());
                    }
                }
            }
        }
        Ok(result)
    }

    fn emit_mimo_twr_data(&self, conn: u64, run: &MtRun, sub: &Subscription) {
        let v = run.view();
        let figures = run.data.figures();
        let (rows, _) = run.data.rows_since(0);
        let scope = scope_now(run, &v);
        let ctx = DataContext {
            view: &v,
            figures: &figures,
            rows: &rows,
            scope: scope.as_ref(),
        };
        let mut arrays = Arrays::new();
        let data = subscribe::data_json(&ctx, sub, &mut arrays);
        let seq = self.seq.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
        match codec::encode(&protocol::event("mimo_twr.data", seq, data), &arrays) {
            Ok(frame) => {
                let _ = self
                    .events
                    .send(Arc::new(Out::To(conn, Feed::MimoTwr, frame)));
            }
            Err(e) => eprintln!("sds-control: mimo_twr.data frame not encoded: {e}"),
        }
    }

    /// Each subscribed connection whose frame is due (every one when `force`).
    fn mimo_twr_data_due(&self, run: &MtRun, force: bool) {
        let now = Instant::now();
        let due: Vec<(u64, Arc<Subscription>)> = {
            let mut displays = self.mimo_twr_displays();
            displays
                .iter_mut()
                .filter(|(_, d)| {
                    force
                        || d.last
                            .is_none_or(|t| now + DATA_SLACK >= t + d.sub.period())
                })
                .map(|(id, d)| {
                    d.last = Some(now);
                    (*id, d.sub.clone())
                })
                .collect()
        };
        for (conn, sub) in due {
            self.emit_mimo_twr_data(conn, run, &sub);
        }
    }

    fn mt_station_ref(inner: &super::Inner) -> StationRef {
        let selected = inner.stations.selected().clone();
        StationRef {
            kind: selected.kind(),
            class: station::class_name(inner.stations.class()),
            devices: inner.stations.device_serials(),
        }
    }

    /// Parse and check `config` against the present table, the stored set it
    /// names and its law.
    async fn mimo_twr_check(&self, config: &Value) -> Result<Checked, MethodError> {
        let mut w = config::parse(config)?;
        let (tbl, table_report, on_sim) = {
            let inner = self.inner.lock().await;
            w.structure = inner.stations.sim_models().twr_structure.clone();
            (
                inner.table.looked_at(),
                table::validate(&inner.table.looked_at(), &inner.ctx()),
                matches!(inner.stations.selected(), Selection::Sim),
            )
        };
        let root = self.opts.data_root.clone();
        let sha = w.config.reference.sha256.clone();
        let set = tokio::task::spawn_blocking(move || reference::load(&root, &sha))
            .await
            .map_err(|e| MethodError::internal(format!("the reference could not be read: {e}")))?;
        let id = w.config.law.id.clone();
        let facts = self
            .with_catalog(move |cat| Ok(crate::mimo_twr::laws::facts(cat, &id)))
            .await?;
        let (report, derived) = config::check(&w, &tbl, set.as_ref(), facts.as_ref());
        let mut all = table_report;
        all.extend(report);
        if on_sim {
            // What Start on the simulator would refuse, all of it and before Start.
            all.warnings.extend(
                sim_reasons(&w, w.structure.as_deref(), &tbl)
                    .into_iter()
                    .map(|(name, words, _)| table::Item::field(name, "station.simulator", words)),
            );
        }
        let derived = if all.errors.is_empty() { derived } else { None };
        Ok((w, all, derived, set.ok().map(Arc::new)))
    }

    pub(super) async fn mimo_twr_configure(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<(Value, Arrays), MethodError> {
        let config = params
            .get("config")
            .filter(|c| c.is_object())
            .ok_or_else(|| {
                MethodError::bad_params("config", "Configuring needs a test configuration.")
            })?;
        let dry_run = protocol::param_bool(params, "dry_run")?.unwrap_or(false);
        let (w, report, derived, set) = self.mimo_twr_check(config).await?;
        let items = |r: &table::Report| -> (Vec<Value>, Vec<Value>) {
            (
                r.errors.iter().map(|i| i.to_json()).collect(),
                r.warnings.iter().map(|i| i.to_json()).collect(),
            )
        };
        if dry_run {
            let (errors, warnings) = items(&report);
            return Ok((
                json!({"errors": errors, "warnings": warnings,
                       "derived": derived.as_ref().map_or(Value::Null, Derived::to_json),
                       "start_waits": start_waits(&report), "views": []}),
                Arrays::new(),
            ));
        }
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        inner.run_active()?;
        if inner.sim_running() {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "run_active",
                "A simulation is running; stop it first.",
            ));
        }
        let (Some(derived), Some(set)) = (derived, set) else {
            return Err(config::config_invalid(&report));
        };
        let run = self.new_mimo_twr_run(&mut inner, w, derived, &set)?;
        let v = run.view();
        Ok((
            json!({"state": view::state_json(Some(&v)), "derived": run.derived,
                   "warnings": items(&report).1, "start_waits": start_waits(&report)}),
            Arrays::new(),
        ))
    }

    fn new_mimo_twr_run(
        &self,
        inner: &mut super::Inner,
        w: WireMt,
        derived: Derived,
        set: &ReadSet,
    ) -> Result<Arc<MtRun>, MethodError> {
        inner.mimo_twr_runs += 1;
        let run_id = format!("mimo-twr-{:04}", inner.mimo_twr_runs);
        let station = Self::mt_station_ref(inner);
        let sim = station.kind == "sim";
        let c = &w.config;
        let initial = MtView {
            run_id: run_id.clone(),
            title: c.title.clone(),
            state: MtState::Configured,
            phase: "idle",
            source: None,
            station,
            structure: if sim { w.structure.clone() } else { None },
            fs_hz: derived.fs_hz,
            record_len: derived.record_len,
            section_start: derived.section_start,
            section_len: derived.section_len,
            actual: false,
            shape: crate::mimo::setup::shape_name(derived.shape),
            controls: w.role_count(ChannelRole::Control),
            drives: w.role_count(ChannelRole::Drive),
            limits: w.role_count(ChannelRole::Limit),
            monitors: w.role_count(ChannelRole::Monitor),
            mode: mode_name(c.ladder.mode),
            levels_db: c.ladder.rungs_db.clone(),
            levels_off: crate::mimo_twr::config::levels_off(c),
            level_db: None,
            rung: None,
            plays: Plays::default(),
            t_s: None,
            alarm: false,
            identification: None,
            prediction: None,
            segmenting: derived.to_json()["segmenting"].clone(),
            last_play: None,
            law: json!({"id": c.law.id, "params": c.law.params}),
            misses: 0,
            end: None,
            streaming: false,
            record: None,
            progress: None,
            unseen_hold: None,
        };
        let shared = Arc::new(Shared::new(initial.clone(), self.mimo_twr_notify.clone()));
        let data = Arc::new(RunData::default());
        let raw = w.raw.clone();
        let wire = Arc::new(w);
        let plan = RunPlan {
            run_id: run_id.clone(),
            cfg: wire.clone(),
            timeout_s: self.opts.timeout.as_secs_f64(),
            derived: derived.to_json(),
            record: self.opts.record.clone(),
            reference: reference::facts(&set.set, &set.folder.display().to_string(), &set.sidecar)
                ["reference"]
                .clone(),
        };
        let (tx, rx) = std::sync::mpsc::channel();
        trun::spawn(plan, initial.clone(), shared.clone(), data.clone(), rx)
            .map_err(|e| MethodError::internal(format!("could not start the run thread: {e}")))?;
        let run = Arc::new(MtRun {
            id: run_id.clone(),
            shared: shared.clone(),
            data,
            config: raw,
            derived: derived.to_json(),
            derived_full: Arc::new(derived),
            wire: wire.clone(),
            jobs: Jobs::new(&run_id, tx),
        });
        inner.mimo_twr = Some(run.clone());
        inner.mimo_twr_rows_sent = 0;
        inner.mimo_twr_ident_sent = false;
        inner.mimo_twr_end_sent = false;
        shared.add_log(
            "state",
            format!(
                "configured \"{}\" on {}",
                wire.title(),
                initial.station.class
            ),
        );
        let _ = self.mimo_twr_notify.send((run_id, Arc::new(initial)));
        Ok(run)
    }

    pub(super) async fn mimo_twr_config(&self) -> Value {
        let inner = self.inner.lock().await;
        match &inner.mimo_twr {
            None => json!({"run_id": null, "config": null, "derived": null, "views": []}),
            Some(run) => json!({"run_id": run.id, "config": run.config,
                                "derived": run.derived, "views": []}),
        }
    }

    /// `mimo_twr.reference.import`: a reference set folder (or its
    /// `reference_set.json`) read, checked as typed values and stored once
    /// under its SHA-256.
    pub(super) async fn mimo_twr_reference_import(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let path = protocol::named_str(params, "path")?
            .map(str::to_owned)
            .ok_or_else(|| {
                MethodError::bad_params("path", "Importing a reference set needs its \"path\".")
            })?;
        let root = self.opts.data_root.clone();
        // `{"reference": {...}}`, the set's facts.
        tokio::task::spawn_blocking(move || reference::import(&root, &path))
            .await
            .map_err(|e| MethodError::internal(format!("the import failed: {e}")))?
    }

    async fn controlled_mimo_twr(&self, conn: &Conn) -> Result<Arc<MtRun>, MethodError> {
        let inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        inner.mimo_twr.clone().ok_or_else(not_configured)
    }

    /// What a run arms on now: the table, the selected station and its law.
    async fn mimo_twr_arm_context(
        &self,
        run: &MtRun,
        by: String,
    ) -> Result<ArmContext, MethodError> {
        let w = run.wire.clone();
        let (tbl, station_plan, hardware, gate_class, revision, devices) = {
            let inner = self.inner.lock().await;
            self.drive_gate(&inner)?;
            let report = table::validate(&inner.table.table, &inner.ctx());
            if !report.errors.is_empty() {
                return Err(super::table_invalid(
                    &report,
                    "on this station, so the run cannot arm",
                ));
            }
            let (plan, hardware) = match inner.stations.selected() {
                Selection::Sim => {
                    inner.stations.no_given_plant("MIMO TWR")?;
                    let now = inner.stations.sim_models().twr_structure.as_deref();
                    (sim_plan(&w, now, &inner.table.table)?, false)
                }
                selected @ (Selection::Ni { .. }
                | Selection::Dt9837 { .. }
                | Selection::Lanxi { .. }) => (
                    station::hardware_plan(selected, &inner.table.table, w.config.fs_hz)?,
                    station::is_physical(inner.stations.class()),
                ),
            };
            (
                inner.table.table.clone(),
                plan,
                hardware,
                inner.stations.class(),
                inner.table.revision,
                inner.stations.devices().to_vec(),
            )
        };
        let root = self.opts.data_root.clone();
        let sha = w.config.reference.sha256.clone();
        let set = tokio::task::spawn_blocking(move || reference::load(&root, &sha))
            .await
            .map_err(|e| {
                MethodError::internal(format!("the reference could not be read: {e}"))
            })??;
        let id = w.config.law.id.clone();
        let given = w.config.law.params.as_object().cloned().unwrap_or_default();
        let root = self.opts.data_root.clone();
        let law = self
            .with_catalog(move |cat| {
                Ok(crate::mimo_twr::laws::resolve(
                    cat,
                    &id,
                    &given,
                    Duration::from_secs(10),
                    hardware,
                    &root,
                ))
            })
            .await?;
        Ok(ArmContext {
            table: tbl,
            station: station_plan,
            scanner: self.opts.scanner.clone(),
            data_root: self.opts.data_root.clone(),
            records_root: self.opts.records_root(),
            bind: self.opts.bind.clone(),
            law,
            reference: Arc::new(set.set),
            revision,
            devices,
            gate_class,
            by,
        })
    }

    pub(super) async fn mimo_twr_arm(
        self: &Arc<Self>,
        conn: &Conn,
        start: bool,
    ) -> Result<Value, MethodError> {
        let run = {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            self.own_pace("MIMO TWR")?;
            let run = inner.mimo_twr.clone().ok_or_else(not_configured)?;
            let v = run.view();
            if v.state == MtState::Finished {
                return Err(MethodError::named(
                    ErrorCode::Refused,
                    "run_finished",
                    "This run has finished; reset or configure again to run.",
                )
                .with_detail(json!({"outcome": v.end.as_ref().map(|e| e.outcome)})));
            }
            if inner.random_live()
                || inner.mimo_live()
                || inner.shock_live()
                || inner.srs_live()
                || inner.sine_live()
                || inner.mixed_live()
                || inner.mimo_mixed_live()
                || inner.twr_live()
                || inner.explorer_live()
                || inner.recorder_live()
                || inner.playback_live()
                || inner.modal_test_live()
                || inner.model_finder_live()
                || inner.mimo_shock_live()
                || inner.mimo_sine_live()
            {
                inner.run_active()?;
            }
            if v.state.is_busy() || (!start && v.state == MtState::Armed) {
                inner.run_active()?;
            }
            if inner.sim_running() {
                return Err(MethodError::named(
                    ErrorCode::Refused,
                    "run_active",
                    "A simulation is running; stop it first.",
                ));
            }
            run
        };
        let ctx = Box::new(
            self.mimo_twr_arm_context(&run, self.operator(conn).await)
                .await?,
        );
        if start {
            run.jobs
                .ask(|reply| Cmd::Start { ctx, reply }, ARM_WAIT)
                .await?;
        } else {
            run.jobs
                .ask(|reply| Cmd::Arm { ctx, reply }, ARM_WAIT)
                .await?;
        }
        self.spawn_mimo_twr_live(run.clone());
        Ok(view::state_json(Some(&run.view())))
    }

    pub(super) async fn mimo_twr_resolve_hold(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        // The unseen drive's hold is answered with one choice; the
        // prediction's, with an answer per held control.
        if let Some(c) = params.get("choice") {
            if params.contains_key("answers") {
                return Err(MethodError::bad_params(
                    "choice",
                    "\"choice\" answers the unseen drive's hold and \"answers\" the \
                     prediction's; give one.",
                ));
            }
            let choice: hertzforge_mimo_twr::UnseenHoldChoice = serde_json::from_value(c.clone())
                .map_err(|_| {
                MethodError::bad_params(
                    "choice",
                    "\"choice\" is \"replay_last\", \"rung_down\" or \"end\".",
                )
            })?;
            let run = self.controlled_mimo_twr(conn).await?;
            let by = self.operator(conn).await;
            run.jobs
                .ask(
                    |reply| Cmd::ResolveUnseenHold { choice, by, reply },
                    wait_for(&run),
                )
                .await?;
            return Ok(view::state_json(Some(&run.view())));
        }
        let given = params
            .get("answers")
            .and_then(Value::as_array)
            .ok_or_else(|| {
                MethodError::bad_params("answers", "\"answers\" is a list, one per held control.")
            })?;
        let mut answers = Vec::new();
        for (i, a) in given.iter().enumerate() {
            let a: HoldAnswer = serde_json::from_value(a.clone()).map_err(|e| {
                MethodError::bad_params(
                    &format!("answers[{i}]"),
                    format!(
                        "An answer is {{\"channel\", \"choice\"}} with \"choice\" \
                         \"judge_reachable\" or \"widen_tolerance\" and its \"gate_pct\": {e}."
                    ),
                )
            })?;
            answers.push(a);
        }
        let run = self.controlled_mimo_twr(conn).await?;
        let by = self.operator(conn).await;
        run.jobs
            .ask(
                |reply| Cmd::ResolveHold { answers, by, reply },
                wait_for(&run),
            )
            .await?;
        Ok(view::state_json(Some(&run.view())))
    }

    pub(super) async fn mimo_twr_proceed(&self, conn: &Conn) -> Result<Value, MethodError> {
        let run = self.controlled_mimo_twr(conn).await?;
        let v = run.view();
        if v.state != MtState::Review {
            return Err(trun::wrong_state(&v, "Proceeding"));
        }
        let by = self.operator(conn).await;
        run.jobs
            .ask(|reply| Cmd::Proceed { by, reply }, wait_for(&run))
            .await?;
        Ok(view::state_json(Some(&run.view())))
    }

    /// `mimo_twr.iterate` (`repeat` false) and `mimo_twr.play`.
    pub(super) async fn mimo_twr_play(
        &self,
        conn: &Conn,
        repeat: bool,
    ) -> Result<Value, MethodError> {
        let run = self.controlled_mimo_twr(conn).await?;
        let verb = if repeat { "A play" } else { "An iteration" };
        if run.wire.config.ladder.mode == LadderMode::Auto {
            return Err(trun::wrong_mode(verb, "auto"));
        }
        let by = self.operator(conn).await;
        run.jobs
            .ask(|reply| Cmd::Play { repeat, by, reply }, wait_for(&run))
            .await?;
        Ok(view::state_json(Some(&run.view())))
    }

    /// `mimo_twr.level`: `{"delta_db": 1}` or `-1`, a rung up or down, or
    /// `{"rung"}`, a rung by its place from 0, in `manual` between plays. Down
    /// goes to any lower rung; up only to the next once the rung has passed.
    pub(super) async fn mimo_twr_level(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let run = self.controlled_mimo_twr(conn).await?;
        let v = run.view();
        let levels: Vec<Value> = v.levels_db.iter().map(|l| protocol::num(*l)).collect();
        let not_a_rung = |message: String| {
            MethodError::named(ErrorCode::BadRequest, "not_a_rung", message)
                .with_detail(json!({"levels_db": levels.clone()}))
        };
        let rung = v.rung.unwrap_or(0);
        let top = v.levels_db.len().saturating_sub(1);
        let to = match (params.get("delta_db"), params.get("rung")) {
            (Some(d), None) => match d.as_i64() {
                Some(1) if rung >= top => {
                    return Err(not_a_rung("The run is at the top rung.".into()))
                }
                Some(-1) if rung == 0 => {
                    return Err(not_a_rung("The run is at the lowest rung.".into()))
                }
                Some(1) => LevelMove::Up,
                Some(-1) => LevelMove::Down,
                _ => {
                    return Err(MethodError::bad_params(
                        "delta_db",
                        "\"delta_db\" is 1 or -1, a rung up or down.",
                    ))
                }
            },
            (None, Some(r)) => match r.as_u64() {
                Some(k) if (k as usize) <= top && !v.levels_db.is_empty() => {
                    LevelMove::Rung(k as usize)
                }
                Some(k) => {
                    return Err(not_a_rung(format!(
                        "The ladder has {} rungs; rung {k} is not one.",
                        v.levels_db.len()
                    )))
                }
                None => {
                    return Err(MethodError::bad_params(
                        "rung",
                        "\"rung\" is a rung's place on the ladder, from 0.",
                    ))
                }
            },
            _ => {
                return Err(MethodError::bad_params(
                    "delta_db",
                    "A level change is {\"delta_db\"} or {\"rung\"}.",
                ))
            }
        };
        if run.wire.config.ladder.mode == LadderMode::Auto {
            return Err(trun::wrong_mode("A rung change", "auto"));
        }
        let by = self.operator(conn).await;
        let level = run
            .jobs
            .ask(|reply| Cmd::Level { to, by, reply }, wait_for(&run))
            .await?;
        Ok(json!({"level_db": protocol::num(level)}))
    }

    /// `mimo_twr.stop` and `mimo_twr.abort`: open to every connection.
    pub(super) async fn mimo_twr_end(
        &self,
        conn: &Conn,
        abort: bool,
    ) -> Result<Value, MethodError> {
        let (run, by) = {
            let inner = self.inner.lock().await;
            let Some(run) = inner.mimo_twr.clone() else {
                return Ok(view::state_json(None));
            };
            (run, inner.session.operator_name(conn.id, &conn.peer))
        };
        if !run.view().state.is_live() {
            return Ok(view::state_json(Some(&run.view())));
        }
        stop_mimo_twr(
            &run,
            if abort { None } else { Some("operator_stop") },
            by,
            true,
        )
        .await;
        Ok(view::state_json(Some(&run.view())))
    }

    pub(super) async fn mimo_twr_reset(&self, conn: &Conn) -> Result<Value, MethodError> {
        let (raw, busy, held) = {
            let inner = self.inner.lock().await;
            inner.session.require_controller(conn.id)?;
            let run = inner.mimo_twr.clone().ok_or_else(not_configured)?;
            let v = run.view();
            (
                run.config.clone(),
                v.state.is_live(),
                v.state == MtState::Held,
            )
        };
        if held {
            // A held run is ended before it is configured again: nothing has
            // played at test level.
            let run = self.inner.lock().await.mimo_twr.clone();
            if let Some(run) = run {
                let by = {
                    let inner = self.inner.lock().await;
                    inner.session.operator_name(conn.id, &conn.peer)
                };
                stop_mimo_twr(&run, Some("operator_stop"), by, true).await;
            }
        } else if busy {
            self.inner.lock().await.run_active()?;
        }
        let (w, report, derived, set) = self.mimo_twr_check(&raw).await?;
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        inner.run_active()?;
        let (Some(derived), Some(set)) = (derived, set) else {
            return Err(config::config_invalid(&report));
        };
        let run = self.new_mimo_twr_run(&mut inner, w, derived, &set)?;
        let v = run.view();
        Ok(view::state_json(Some(&v)))
    }

    pub(super) async fn mimo_twr_clear(&self, conn: &Conn) -> Result<Value, MethodError> {
        let mut inner = self.inner.lock().await;
        inner.session.require_controller(conn.id)?;
        if inner.mimo_twr_live() {
            inner.run_active()?;
        }
        inner.mimo_twr = None;
        let state = view::state_json(None);
        inner.mimo_twr_state_key = view::state_key(None);
        self.emit("mimo_twr.state", state.clone());
        Ok(state)
    }

    pub(super) async fn mimo_twr_state_now(&self) -> Value {
        let inner = self.inner.lock().await;
        let v = inner.mimo_twr.as_ref().map(|r| r.view());
        view::state_json(v.as_deref())
    }

    pub(super) async fn mimo_twr_log(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let since = since_param(params)?;
        let inner = self.inner.lock().await;
        let (entries, next) = match &inner.mimo_twr {
            Some(r) => r.log_since(since),
            None => (Vec::new(), 0),
        };
        Ok(
            json!({"entries": entries.iter().map(|e| e.to_json()).collect::<Vec<_>>(),
                  "next": next}),
        )
    }

    pub(super) async fn mimo_twr_plays(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let since = since_param(params)?;
        let run = self.inner.lock().await.mimo_twr.clone();
        let (rows, next) = match &run {
            Some(r) => r.data.rows_since(since),
            None => (Vec::new(), 0),
        };
        Ok(json!({"plays": rows, "next": next}))
    }

    /// `mimo_twr.record`: one play's row, with its measured record as views
    /// while the service keeps it (the last plays'; see
    /// [`crate::mimo_twr::RECORDS_HELD`]), else none: every play's inputs and
    /// drives are in the run's streams.
    pub(super) async fn mimo_twr_record(
        &self,
        params: &Map<String, Value>,
    ) -> Result<(Value, Arrays), MethodError> {
        let index = params.get("index").and_then(Value::as_u64).ok_or_else(|| {
            MethodError::bad_params("index", "\"index\" is a play, from its row's index")
        })?;
        let run = self.inner.lock().await.mimo_twr.clone();
        let row = run
            .as_ref()
            .and_then(|r| {
                r.data
                    .rows_since(0)
                    .0
                    .into_iter()
                    .find(|x| x["index"] == index)
            })
            .ok_or_else(|| {
                MethodError::named(
                    ErrorCode::NotFound,
                    "play_unknown",
                    format!("No play {index} in this run."),
                )
            })?;
        let points = match params.get("points") {
            None | Some(Value::Null) => Some(subscribe::DEFAULT_POINTS),
            Some(v) => match v.as_u64() {
                Some(p)
                    if (subscribe::MIN_POINTS as u64..=subscribe::MAX_POINTS as u64)
                        .contains(&p) =>
                {
                    Some(p as usize)
                }
                _ => {
                    return Err(MethodError::bad_params(
                        "points",
                        format!(
                            "\"points\" is {} to {}.",
                            subscribe::MIN_POINTS,
                            subscribe::MAX_POINTS
                        ),
                    ))
                }
            },
        };
        let mut arrays = Arrays::new();
        let views = match run
            .as_ref()
            .and_then(|r| r.data.record(index).map(|x| (r, x)))
        {
            Some((r, rec)) => subscribe::record_views(&r.data.figures(), &rec, points, &mut arrays),
            None => Vec::new(),
        };
        Ok((json!({"play": row, "views": views}), arrays))
    }

    /// `mimo_twr.report`: the run's summary as its state and rows give it.
    pub(super) async fn mimo_twr_report(&self) -> Value {
        let run = self.inner.lock().await.mimo_twr.clone();
        match run {
            None => json!({"report": null}),
            Some(r) => {
                let v = r.view();
                json!({"report": {"state": view::state_json(Some(&v)), "config": r.config,
                                  "derived": r.derived, "plays": r.data.rows_since(0).0}})
            }
        }
    }

    /// A run published `v`: `mimo_twr.state` when what it shows changed, its
    /// new log entries, and a `mimo_twr.play` for each new play.
    pub(super) async fn mimo_twr_changed(&self, run_id: &str, _v: &MtView) {
        let mut inner = self.inner.lock().await;
        let Some(run) = inner.mimo_twr.clone() else {
            return;
        };
        if run.id != run_id {
            return;
        }
        let shown = run.view();
        let key = view::state_key(Some(&shown));
        if key != inner.mimo_twr_state_key {
            inner.mimo_twr_state_key = key;
            self.emit("mimo_twr.state", view::state_json(Some(&shown)));
        }
        let since = if inner.mimo_twr_log_sent.0 == run.id {
            inner.mimo_twr_log_sent.1
        } else {
            0
        };
        let (entries, next) = run.log_since(since);
        inner.mimo_twr_log_sent = (run.id.clone(), next);
        if !entries.is_empty() {
            self.emit(
                "mimo_twr.log",
                json!({"run_id": run.id,
                       "entries": entries.iter().map(|e| e.to_json()).collect::<Vec<_>>()}),
            );
        }
        let rows_now = run.data.row_count();
        let first_new = inner.mimo_twr_rows_sent;
        inner.mimo_twr_rows_sent = rows_now;
        // Identification's end and the prediction are one step of the run: the
        // view gains both at once.
        let ident_new = shown.identification.is_some() && !inner.mimo_twr_ident_sent;
        inner.mimo_twr_ident_sent = shown.identification.is_some();
        let finished = shown.state == MtState::Finished && !inner.mimo_twr_end_sent;
        inner.mimo_twr_end_sent = shown.state == MtState::Finished;
        drop(inner);
        let (rows, _) = run.data.rows_since(first_new);
        let new_rows = !rows.is_empty();
        for row in rows {
            self.emit("mimo_twr.play", json!({"run_id": run.id, "play": row}));
        }
        if new_rows || ident_new || finished {
            self.mimo_twr_data_due(&run, true);
        }
    }

    /// Publish `run`'s `mimo_twr.live` five times a second until it has
    /// finished, then once more with the final state.
    fn spawn_mimo_twr_live(self: &Arc<Self>, run: Arc<MtRun>) {
        if run
            .shared
            .live_started
            .swap(true, std::sync::atomic::Ordering::SeqCst)
        {
            return;
        }
        let svc = self.clone();
        tokio::spawn(async move {
            let mut tick = tokio::time::interval(LIVE_TICK);
            tick.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            let mut last_live: Option<Instant> = None;
            loop {
                tick.tick().await;
                let current = svc
                    .inner
                    .lock()
                    .await
                    .mimo_twr
                    .as_ref()
                    .is_some_and(|r| Arc::ptr_eq(r, &run));
                let v = run.view();
                if !v.streaming {
                    if !current {
                        break;
                    }
                    continue;
                }
                let last = v.state == MtState::Finished || !current;
                let now = Instant::now();
                if last || last_live.is_none_or(|t| now >= t + DISPLAY_PERIOD - DATA_SLACK) {
                    last_live = Some(now);
                    let seq = svc.seq.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                    // For the connections without a MIMO TWR subscription of
                    // their own; a subscribed one has its `mimo_twr.data`.
                    let mut arrays = Arrays::new();
                    let live = view::live_json(&v, live_scope(&run, &v, &mut arrays));
                    match codec::encode(&protocol::event("mimo_twr.live", seq, live), &arrays) {
                        Ok(frame) => {
                            let _ = svc
                                .events
                                .send(Arc::new(Out::DefaultLive(Feed::MimoTwr, frame)));
                        }
                        Err(e) => eprintln!("sds-control: mimo_twr.live frame not encoded: {e}"),
                    }
                }
                // While a play is in flight a subscribed screen gets its frame
                // at its rate, with the play's progress.
                if v.progress.is_some() && current {
                    svc.mimo_twr_data_due(&run, false);
                }
                if last {
                    break;
                }
            }
        });
    }
}

/// What Start would refuse as things are, all of it: `[{"reason", "message"}]`.
fn start_waits(report: &table::Report) -> Vec<Value> {
    report
        .warnings
        .iter()
        .map(|i| i.to_json())
        .filter(|i| i["field"] == "station.simulator")
        .map(|i| json!({"reason": i["reason"], "message": i["message"]}))
        .collect()
}

/// Why the simulator cannot run `w` on `table` with the structure `chosen` now, every reason
/// there is: each its name, its words and its detail. None when it can.
fn sim_reasons(
    w: &WireMt,
    chosen: Option<&str>,
    table: &hertzforge_channel_table::ChannelTable,
) -> Vec<(&'static str, String, Value)> {
    use hertzforge_channel_table::ChannelRole as TR;
    use hertzforge_station::SimTwrStructure;
    let count = |roles: &[TR]| {
        table
            .channels
            .iter()
            .filter(|c| c.enabled && roles.contains(&c.role))
            .count()
    };
    let (inputs, drives) = (count(&[TR::Control, TR::Monitor]), count(&[TR::Drive]));
    let names = station::twr_structure_names();
    let Some(name) = chosen else {
        // One that would be refused next is not offered as if it would do.
        let fits: Vec<&str> = names
            .iter()
            .copied()
            .filter(|n| {
                SimTwrStructure::from_name(n).is_some_and(|s| {
                    s.dims() == (inputs, drives) && (w.config.fs_hz - s.rate_hz()).abs() <= 1e-9
                })
            })
            .collect();
        let which = if fits.is_empty() {
            format!(
                "none of them has {inputs} inputs and {drives} drives at {} Hz, so this setup \
                 cannot run on the simulator as it is",
                protocol::num(w.config.fs_hz)
            )
        } else {
            format!("this setup fits {}", fits.join(", "))
        };
        return vec![(
            "structure_not_chosen",
            format!(
                "MIMO TWR on the simulator plays one of its structures; choose one with the \
                 station's simulator models ({}). Of these, {which}.",
                names.join(", ")
            ),
            json!({"fits": fits}),
        )];
    };
    let Some(s) = SimTwrStructure::from_name(name) else {
        return vec![(
            "arm_refused",
            format!("No simulator structure \"{name}\"."),
            json!({"structure": name}),
        )];
    };
    let mut reasons = Vec::new();
    let (n_out, n_d) = s.dims();
    if (inputs, drives) != (n_out, n_d) {
        reasons.push((
            "arm_refused",
            format!(
                "The simulator's structure \"{name}\" has {n_out} responses and {n_d} drives; \
                 the table has {inputs} enabled inputs and {drives} drives. Enable that many rows."
            ),
            json!({"structure": name, "inputs": n_out, "drives": n_d}),
        ));
    }
    if (w.config.fs_hz - s.rate_hz()).abs() > 1e-9 {
        reasons.push((
            "arm_refused",
            format!(
                "The simulator's structure \"{name}\" plays at {} Hz; the run asks {} Hz.",
                protocol::num(s.rate_hz()),
                protocol::num(w.config.fs_hz)
            ),
            json!({"structure": name, "rate_hz": s.rate_hz()}),
        ));
    }
    reasons
}

/// The simulator station for `w` on `table`: the structure the station names now, at its own
/// rate, the table its size. Never the default simulator. A refusal says every reason, the
/// models having changed since the setup was applied among them.
fn sim_plan(
    w: &WireMt,
    now: Option<&str>,
    table: &hertzforge_channel_table::ChannelTable,
) -> Result<StationPlan, MethodError> {
    let changed = station::models_unchanged(w.structure.as_deref(), now).err();
    let reasons = sim_reasons(w, now, table);
    if changed.is_none() && reasons.is_empty() {
        if let Some(s) = now.and_then(hertzforge_station::SimTwrStructure::from_name) {
            return Ok(StationPlan::twr(s));
        }
    }
    let mut words: Vec<String> = reasons.iter().map(|r| r.1.clone()).collect();
    let mut detail = reasons.first().map_or(Value::Null, |r| r.2.clone());
    if let Some(d) = detail.as_object_mut() {
        if words.len() + usize::from(changed.is_some()) > 1 {
            d.insert("reasons".into(), json!(words));
        }
    }
    let named = reasons.first().map_or("arm_refused", |r| r.0);
    match changed {
        Some(e) if reasons.is_empty() => Err(e),
        Some(e) => {
            words.push(e.message.clone());
            if let Some(d) = detail.as_object_mut() {
                d.insert("reasons".into(), json!(words));
            }
            Err(MethodError::named(ErrorCode::Refused, named, words.join(" ")).with_detail(detail))
        }
        None => {
            Err(MethodError::named(ErrorCode::Refused, named, words.join(" ")).with_detail(detail))
        }
    }
}

/// The station's last inputs while `v` has a play in flight.
fn scope_now(run: &MtRun, v: &MtView) -> Option<subscribe::ScopeNow> {
    v.progress?;
    let ring = match run.data.scope.lock() {
        Ok(g) => g.clone(),
        Err(p) => p.into_inner().clone(),
    };
    let end = run
        .shared
        .station_frame
        .load(std::sync::atomic::Ordering::Relaxed);
    Some(subscribe::ScopeNow {
        ring,
        end_frame: if end == crate::random::run::NO_FRAME {
            0
        } else {
            end
        },
    })
}

/// The live frame's views: the first control's scope while a play is in
/// flight, as TWR's live frame carries its Scope.
fn live_scope(run: &MtRun, v: &MtView, arrays: &mut Arrays) -> Vec<Value> {
    let Some(sc) = scope_now(run, v) else {
        return Vec::new();
    };
    let figures = run.data.figures();
    let plot = subscribe::Plot {
        id: "scope".into(),
        quantity: subscribe::Quantity::Scope,
        channel: None,
        points: Some(subscribe::DEFAULT_POINTS),
    };
    let ctx = DataContext {
        view: v,
        figures: &figures,
        rows: &[],
        scope: Some(&sc),
    };
    subscribe::plot_views(&plot, &ctx, arrays)
}

fn since_param(params: &Map<String, Value>) -> Result<u64, MethodError> {
    match params.get("since") {
        None | Some(Value::Null) => Ok(0),
        Some(v) => v
            .as_u64()
            .ok_or_else(|| MethodError::bad_params("since", "\"since\" is a whole number from 0")),
    }
}

/// End `run`: the controlled stop with `outcome` (`None`: the abort), raised
/// on the run's signals and the engine's flags first, then queued.
pub(super) async fn stop_mimo_twr(
    run: &MtRun,
    outcome: Option<&'static str>,
    by: String,
    wait: bool,
) {
    if !run.view().state.is_live() {
        return;
    }
    run.signal(outcome, &by);
    let w = wait_for(run);
    match outcome {
        None => {
            let _ = run.jobs.ask(|reply| Cmd::Abort { by, reply }, w).await;
        }
        Some(outcome) if wait => {
            let _ = run
                .jobs
                .ask(
                    |reply| Cmd::Stop {
                        outcome,
                        by,
                        reply: Some(reply),
                    },
                    w,
                )
                .await;
        }
        Some(outcome) => {
            let _ = run.jobs.send(Cmd::Stop {
                outcome,
                by,
                reply: None,
            });
        }
    }
}

/// How long a shutdown waits for a run's controlled stop: the play in flight
/// plays to its end.
pub(super) fn shutdown_patience(run: &MtRun) -> Duration {
    wait_for(run)
}
