/**
 * Mock Model Finder (schema/PROTOCOL.md, "Model Finder"), on the mock control service's run slot
 * and controller seat: a plan from the ladder, two surveys, a burst to a level, and the closing
 * survey, each a few ticks long. `abruptAt` makes the burst with that number hold the run until it
 * is released (`holdWhat` says as what), and `failsAs` ends the run at its first survey by name. It refuses by the service's own reasons: hardware `simulator_only`,
 * a ceiling over 75 percent in the setup `ceiling_needs_person`, an agent `person_only`. Every
 * number is synthetic, made only so the shell has something to draw; nothing here is the service's
 * plan, prediction or verdict.
 */
import {
	FINDER_PROTECTIONS,
	type FinderBurst,
	type FinderChanged,
	type FinderClosing,
	type FinderCheck,
	type FinderConfig,
	type FinderEndReason,
	type FinderHoldWhat,
	type FinderLogEntry,
	type FinderPart,
	type FinderPlan,
	type FinderPlaying,
	type FinderPrediction,
	type FinderProtectionId,
	type FinderReleaseAction,
	type FinderRun,
	type FinderState,
	type FinderLeftOut
} from '../modelFinder';
import type { ReportItem } from '../types';
import type { ShockMockHost } from './shock';
import { MockError, type MockConnection, type MockMethod } from './socket';

const TICK_MS = 20;
/** Seconds of the run a part of the mock takes. */
const PART_S = 2;
const FRAME_S = 1;

export interface ModelFinderMock {
	isLive(): boolean;
	liveId(): string | null;
	seatExpired(): void;
	methods: Record<string, MockMethod>;
}

export type ModelFinderMockHost = Pick<ShockMockHost, 'speed' | 'own' | 'otherRun' | 'broadcast' | 'rows' | 'station' | 'clientName'> & {
	recordFolder: (runId: string) => string;
	/** The burst whose step is abrupt, from 1; none when absent. */
	abruptAt?: number;
	/** What that burst holds as; an abrupt step when absent. */
	holdWhat?: Extract<FinderHoldWhat, 'abrupt' | 'not_judged' | 'far_over' | 'limit_gauge' | 'control_gauge'>;
	/** The register of holds cannot be written: nothing is armed, released or surveyed again. */
	noRegister?: boolean;
	/** An earlier run left a hold open on these channels: the run holds before it drives. */
	earlierHold?: boolean;
	/** The level the closing survey stays at, dB under its own. */
	closingStageDb?: -6 | -12;
	/** The first closing survey is cut over a limit, and held. */
	closingOverLimit?: boolean;
	/** The first survey cannot be used, for this reason. */
	failsAs?: FinderEndReason;
	/** The closing survey reads as an article on its way back. */
	comingBack?: boolean;
	/** The article differs at the end, and in this many surveys taken again after it. */
	differs?: number;
	/** The station is not armed without a ceiling a person typed. */
	needsCeiling?: boolean;
	/** The connection is an agent's: what only a person may do is refused it. */
	isAgent?: (conn: MockConnection) => boolean;
};

function refuse(reason: string, message: string, detail?: Record<string, unknown>): never {
	throw new MockError('refused', message, reason as never, detail);
}
const bad = (param: string, message: string): never => {
	throw new MockError('bad_request', message, 'bad_params', { param });
};
const amplitude = (db: number) => 10 ** (db / 20);
const round = (v: number, d = 4) => Number(v.toFixed(d));

const LABELS: Record<FinderProtectionId, [string, Record<string, number>]> = {
	measured_limit: ['Limit on the Measured Response', { cut_db: 2, hold_db: 1, early_db: 2.5, false_cut_percent: 1, move_shift_percent: 2, move_db: 3, quick_db: 3, frame_db: 5 }],
	widened_dips: ['Widened Dips', { shift_percent: 4, slack_db: 3 }],
	neighbor_bound: ['Bound Against Neighboring Lines', { octaves: 0.375, over_db: 10 }]
};

const STAGES = [-6, -3, 0];

export function createModelFinderMock(host: ModelFinderMockHost): ModelFinderMock {
	let run: FinderRun | null = null;
	let config: FinderConfig | null = null;
	let check: FinderCheck | null = null;
	let count = 0;
	let log: FinderLogEntry[] = [];
	let timer: ReturnType<typeof setInterval> | null = null;
	let clock = 0;
	let queue: FinderPart[] = [];
	let leftOpen = host.earlierHold ?? false;
	let overLimit = host.closingOverLimit ?? false;

	const isLive = () => !!run && ['starting', 'armed', 'running', 'held', 'stopping'].includes(run.state);
	const send = () => host.broadcast('model_finder.status', (run ?? { run_id: null, state: 'none' }) as unknown as Record<string, unknown>);
	const say = (kind: string, text: string) => {
		const e = { seq: log.length, at_unix: Date.now() / 1000, frame: 0, kind, text };
		log.push(e);
		if (run) host.broadcast('model_finder.log', { run_id: run.run_id, entries: [e] });
	};

	function planOf(c: FinderConfig, percent: number): FinderPlan {
		const rows = host.rows();
		const name = (channel: number) => rows.find((r) => r.index === channel)?.description || `Channel ${channel}`;
		const ceiling_db = 20 * Math.log10(percent / 100);
		const ladder = c.levels?.ladder_db ?? [-12, -6, 0];
		const controls = c.channels.controls;
		const limits = c.channels.limits ?? [];
		const others = rows.filter((r) => r.enabled && r.role === 'monitor' && !limits.some((l) => l.channel === r.index));
		let at = 0;
		const row = (part: FinderPlan['rows'][number]['part'], level_db: number | null) => {
			const response_db = level_db === null ? -20 : level_db + ceiling_db;
			const out = {
				part,
				level_db,
				response_db: round(response_db),
				response_percent: round(100 * amplitude(response_db)),
				control_rms: controls.map((x) => ({ channel: x.channel, rms: round(amplitude(response_db)) })),
				start_s: at,
				time_s: PART_S,
				full_level_s: round(PART_S * amplitude(response_db) ** 2),
				ceiling_s: round(PART_S * amplitude(response_db - ceiling_db) ** 2),
				predicted: null
			};
			at += PART_S;
			return out;
		};
		const list = [row('opening_survey_1', null), row('opening_survey_2', null), ...ladder.map((l) => row('level', l)), row('closing_survey', null)];
		const sum = (k: 'time_s' | 'full_level_s' | 'ceiling_s') => round(list.reduce((n, r) => n + r[k], 0));
		return {
			grid: { fs_hz: c.estimation.fs_hz, n_pts: c.estimation.n_pts, df_hz: c.estimation.fs_hz / c.estimation.n_pts, band_hz: [20, 1000], frame_s: FRAME_S },
			gauges: [
				...controls.map((x) => ({ channel: x.channel, label: name(x.channel), unit: 'g', role: 'control' as const })),
				...limits.map((x) => ({ channel: x.channel, label: name(x.channel), unit: 'g', role: 'limit' as const })),
				...others.map((x) => ({ channel: x.index, label: name(x.index), unit: 'g', role: 'monitor' as const }))
			],
			drives: c.channels.drives.map((x) => ({ channel: x.channel, label: name(x.channel), ceiling_vrms: x.ceiling_vrms, peak_v: x.peak_v ?? null })),
			series: c.series.map((s, i) => ({ name: s.name, below_highest_db: 6 * (c.series.length - 1 - i), control_rms: controls.map((x) => ({ channel: x.channel, rms: 1 })), shaped_to: i === c.series.length - 1 })),
			ceiling_percent: percent,
			ceiling_db: round(ceiling_db),
			burst: { frames: c.levels?.burst_frames ?? 32, time_s: PART_S, entry_db: [-6, -3] },
			growth_cap_db: c.levels?.growth_cap_db ?? 3,
			gauge_drop_db: c.levels?.gauge_drop_db ?? c.levels?.limit_gauge_drop_db ?? 10,
			limit_gauge_drop_db: c.levels?.gauge_drop_db ?? c.levels?.limit_gauge_drop_db ?? 10,
			budget_s: c.levels?.exposure_budget_s ?? round(3 * sum('ceiling_s')),
			budget_from: c.levels?.exposure_budget_s == null ? 'plan' : 'configuration',
			rows: list,
			time_s: sum('time_s'),
			longest_s: sum('time_s') + 300,
			full_level_s: sum('full_level_s'),
			ceiling_s: sum('ceiling_s'),
			monitors_without_limit: others.map((x) => x.index)
		};
	}

	function judge(c: FinderConfig): FinderCheck {
		const errors: ReportItem[] = [];
		const add = (reason: string, field: string, message: string) => errors.push({ reason, field, message } as unknown as ReportItem);
		const levels = c.levels ?? {};
		c.channels.drives.forEach((d, i) => {
			if (!(d.ceiling_vrms > 0 && d.ceiling_vrms <= 10)) add('out_of_range', `config.channels.drives[${i}].ceiling_vrms`, 'A drive ceiling is above 0 and at most 10 V rms.');
		});
		if ((levels.ceiling_percent ?? 75) > 75) add('ceiling_needs_person', 'config.levels.ceiling_percent', 'A ceiling over 75 percent is set by a person, on the configured run.');
		const ladder = levels.ladder_db ?? [-12, -6, 0];
		if (ladder.some((v, i) => v > 0 || (i > 0 && v <= ladder[i - 1]))) add('out_of_range', 'config.levels.ladder_db', 'The levels rise, and none is over the ceiling.');
		const sim = host.station().ref.class === 'sim';
		return {
			ok: !errors.length,
			errors,
			warnings: [{ reason: 'plan_note', field: 'config', message: 'A drive has no shaker record: its force, velocity and stroke are not checked.' } as unknown as ReportItem],
			runs_here: sim ? { allowed: true, reason: null, message: null } : { allowed: false, reason: 'simulator_only', message: SIM_ONLY },
			plan: errors.length ? null : planOf(c, levels.ceiling_percent ?? 75)
		};
	}
	const SIM_ONLY = 'The Model Finder runs only on the simulator. Select the simulator to run it.';
	const simOnly = () => {
		if (host.station().ref.class !== 'sim') refuse('simulator_only', SIM_ONLY);
	};

	function fresh(plan: FinderPlan): FinderRun {
		const station = host.station();
		return {
			run_id: `model-finder-${String(++count).padStart(4, '0')}`,
			title: config?.title ?? '',
			source: station.source,
			station_class: station.ref.class,
			state: 'configured',
			part: null,
			plan,
			identity: { design: { name: config?.identity?.design?.name || config?.article || '', part_number: config?.identity?.design?.part_number, revision: config?.identity?.design?.revision }, unit: config?.identity?.unit?.serial ? { serial: config.identity.unit.serial } : null },
			ceiling: { percent: plan.ceiling_percent, changed: null, ...(host.needsCeiling && { needed: true as const }) },
			clock: { started_unix: null, elapsed_s: 0, driven_s: 0, left_s: plan.time_s },
			playing: null,
			next: null,
			upcoming: upcoming(plan, 0),
			protections: Object.fromEntries(FINDER_PROTECTIONS.map((p) => [p, { on: true, label: LABELS[p][0], settings: LABELS[p][1], changed: null }])) as FinderRun['protections'],
			progress: { next_db: plan.rows.find((r) => r.part === 'level')?.level_db ?? null, levels_done: 0, levels_planned: plan.rows.filter((r) => r.part === 'level').length, driven_s: 0, left_s: plan.time_s },
			surveys: [],
			repeat: null,
			bursts: [],
			resonances: [],
			exposure: { driven_s: 0, ceiling_s: 0, budget_s: plan.budget_s, left_s: plan.budget_s, highest: [] },
			hold: null,
			released: [],
			closing: null,
			model: null,
			model_problem: null,
			record: null,
			end: null
		};
	}
	const update = (patch: Partial<FinderRun>) => {
		if (run) run = { ...run, ...patch };
		if (run) run = { ...run, clock: clockOf(run) };
		send();
	};
	function clockOf(r: FinderRun): FinderRun['clock'] {
		const { started_unix } = r.clock;
		const driven_s = r.progress.driven_s + (r.state === 'running' && r.part !== 'noise' ? Math.min(clock, PART_S) : 0);
		return { started_unix, elapsed_s: started_unix === null ? 0 : (r.end?.at_unix ?? Date.now() / 1000) - started_unix, driven_s, left_s: r.state === 'finished' ? 0 : Math.max(0, r.plan.time_s - driven_s) };
	}
	function upcoming(plan: FinderPlan, done: number): FinderRun['upcoming'] {
		return plan.rows.filter((x) => x.part === 'level').slice(done).map((x) => ({ asked_db: x.level_db as number, response_db: x.response_db, kind: 'ladder' }));
	}
	function predictionOf(r: FinderRun, level: number): FinderPrediction {
		const row = r.plan.rows.find((x) => x.part === 'level' && x.level_db === level) as FinderPlan['rows'][number];
		return { asked_db: level, response_db: row.response_db, kind: 'ladder', gauges: r.plan.gauges.map((g) => ({ channel: g.channel, rms: round(amplitude(row.response_db)) })), drives: r.plan.drives.map((d) => ({ channel: d.channel, rms_v: round(0.4 * d.ceiling_vrms * amplitude(level)), ceiling_percent: round(40 * amplitude(level)) })), ratings: r.plan.drives.slice(0, 1).map((d) => ({ channel: d.channel, label: 'Force', unit: 'lbf', predicted: round(50 * amplitude(level)), rating: 100, percent: round(50 * amplitude(level)) })), lowered_lines: { neighbor_bound: 0, widened_dips: 6, growth_cap: 0, response_limits: 3 }, notches: [{ from_hz: 137, to_hz: 149, hz: 143, depth_db: 9.5, by: 'widened_dips', channel: null }, { from_hz: 210, to_hz: 215, hz: 212, depth_db: round(6 + level / 2), by: 'response_limits', channel: r.plan.gauges[0].channel }].filter((x) => x.depth_db >= 1) as FinderPrediction['notches'], refused: [] };
	}
	function playingOf(r: FinderRun): FinderPlaying | null {
		if (r.state !== 'running' || r.part !== 'climb') return null;
		const level = levelsOf(r)[r.bursts.length];
		const stage = Math.min(STAGES.length - 1, Math.floor((clock / PART_S) * STAGES.length));
		const predicted = predictionOf(r, level);
		return { asked_db: level, response_db: predicted.response_db, kind: 'ladder', stages_db: STAGES, stage, level_db: level + STAGES[stage], settling: false, frames: 1, frames_planned: 8, burst_frames: 8 * stage + 1, burst_frames_planned: 8 * STAGES.length, held: null, time_s: clock, ceiling_s: 0, highest: { over_db: -7.5, channel: r.plan.gauges[0].channel, hz: 143, frames: 2, stage_db: STAGES[stage] }, predicted };
	}
	/** The plan with the prediction of each level still to come; a played one keeps its last. */
	const predicted = (r: FinderRun): FinderPlan => ({ ...r.plan, rows: r.plan.rows.map((x) => (x.part !== 'level' || r.bursts.some((b) => b.asked_db === x.level_db) ? x : { ...x, predicted: predictionOf(r, x.level_db as number) })) });
	const levelsOf = (r: FinderRun) => r.plan.rows.filter((x) => x.part === 'level').map((x) => x.level_db as number);

	/** What an end breaks off: whatever was playing. */
	function leftOut(outcome: NonNullable<FinderRun['end']>['outcome'], by: string | null): FinderLeftOut | null {
		const part = run?.part;
		const how = outcome === 'aborted' ? 'aborted' : outcome === 'operator_stop' ? 'stopped' : null;
		if (!run || run.state !== 'running' || !how || !part || part === 'noise' || part === 'survey_again') return null;
		const p = part === 'climb' ? run.playing : null;
		if (part === 'climb' && !p) return null;
		const what = p ? `the burst ${-p.asked_db} dB under the ceiling` : `the ${part === 'closing_survey' ? 'closing' : part === 'opening_survey_1' ? 'first opening' : 'second opening'} survey`;
		return { part, burst: p ? run.bursts.length + 1 : null, asked_db: p?.asked_db ?? null, time_s: clock, highest: p?.highest ?? null, ended_by: how === 'aborted' ? 'abort' : 'stop', by, message: `Not finished, left out: ${what}. It was ${how} by ${by} after ${clock.toFixed(1)} s of drive.` };
	}

	function finish(outcome: NonNullable<FinderRun['end']>['outcome'], message: string, by: string | null, emergency = false, reason: FinderEndReason | null = null) {
		if (!run) return;
		if (timer) clearInterval(timer);
		timer = null;
		const stored = outcome !== 'aborted' && run.surveys.length >= 2;
		const design = config?.identity?.design;
		const open = run.state === 'held' ? run.hold : null;
		update({
			state: 'finished',
			part: null,
			hold: null,
			playing: null,
			next: null,
			upcoming: [],
			progress: { ...run.progress, left_s: 0 },
			model: stored ? { folder: `${run.record?.folder}/model`, content_hash: `sha256:${'0f'.repeat(32)}`, made_by: 'model_finder', design: { name: design?.name ?? config?.article ?? '', part_number: design?.part_number, revision: design?.revision }, unit: { serial: config?.identity?.unit?.serial }, levels: 1 + run.bursts.length, highest_db: run.bursts.at(-1)?.response_db ?? null, reached_db: round((run.bursts.at(-1)?.response_db ?? -20) - 0.8), band_hz: run.plan.grid.band_hz, df_hz: run.plan.grid.df_hz, stored_unix: Date.now() / 1000 } : null,
			model_problem: stored ? null : outcome === 'aborted' ? 'An aborted run stores no model.' : outcome === 'failed' ? 'A run that failed stores no model.' : 'The opening surveys were not both measured.',
			end: { outcome, reason, message, emergency_stop: emergency, by, at_unix: Date.now() / 1000, stopped_at: outcome === 'aborted' ? { samples: 256, of: 4096 } : null, part: run.part, hold: open && { what: open.what, part: open.part, recorded: !host.noRegister }, left_out: leftOut(outcome, by) }
		});
		say('end', message);
	}

	function burst(level: number): FinderBurst {
		const r = run as FinderRun;
		const n = r.bursts.length + 1;
		const holds = host.abruptAt === n ? (host.holdWhat ?? 'abrupt') : null;
		const abrupt = holds === 'abrupt';
		const row = r.plan.rows.find((x) => x.part === 'level' && x.level_db === level) ?? r.plan.rows[2];
		const watched = r.plan.gauges.filter((g) => g.role !== 'monitor');
		return {
			n,
			asked_db: level,
			response_db: row.response_db,
			kind: 'ladder',
			outcome: { what: 'completed', message: 'Played to its level.', worst: null },
			reached_db: level,
			stages_db: [-6, -3, 0],
			time_s: PART_S,
			ceiling_s: row.ceiling_s,
			controls: row.control_rms.map((c) => ({ channel: c.channel, asked_rms: c.rms, predicted_rms: c.rms, measured_rms: round(c.rms * (abrupt ? 1.5 : 1.03)), error_rms_db: abrupt ? 3.5 : 0.26, largest_error_db: abrupt ? 7.5 : 0.9, largest_error_hz: 143 })),
			drives: r.plan.drives.map((d) => ({ channel: d.channel, rms_v: round(0.4 * d.ceiling_vrms * amplitude(level)), ceiling_percent: round(40 * amplitude(level)) })),
			headroom: watched.map((g) => ({ channel: g.channel, headroom_db: round(2.5 - level), hz: 143 })),
			worst_measured: null,
			worst_expected: null,
			highest: holds === 'far_over' ? { over_db: 7.5, channel: watched[0].channel, hz: 143, frames: 2, stage_db: 0 } : { over_db: round(level - 2.5), channel: watched[0].channel, hz: 143, frames: 2, stage_db: 0 },
			over_limit: { time_s: holds === 'far_over' ? 0.5 : 0, equivalents: [4, 8].map((exponent) => ({ exponent, seconds: holds === 'far_over' ? 2 * exponent : 0 })) },
			lowered_lines: { neighbor_bound: 0, widened_dips: 6, growth_cap: 0, response_limits: 0 },
			verdict: holds === 'not_judged'
				? { what: 'not_judged', label: 'Not Judged', message: 'The averages scattered too much to tell a smooth change with level from an abrupt one.', reasons: ['the averages at gauge 1 scatter by 2.1 dB'], error_rms_db: [2.1], away_rms_db: [2], share_of_bound: 0, half_step: false }
				: abrupt
				? { what: 'abrupt', label: 'Abrupt', message: 'The response jumped between two levels.', reasons: ['A resonance moved from 141.0 Hz to 134.0 Hz.'], error_rms_db: [3.5], away_rms_db: [2], share_of_bound: 1.6, half_step: false }
				: { what: 'as_predicted', label: 'As Predicted', message: 'The response matched its prediction.', reasons: [], error_rms_db: [0.26], away_rms_db: [0.2], share_of_bound: 0.2, half_step: false }
		};
	}

	function closingOf(): FinderClosing {
		const rest = { current_below: 5, changed_above: 10, stage_db: host.closingStageDb ?? 0, set_aside: [], original: null, again: [] };
		if (host.comingBack) return { ...rest, verdict: 'coming_back', size: 'drifted', label: 'Not Back Within the Time Allowed', message: 'The article was not back within the time allowed.', reading: 7.5, surveys: 12, after_s: 11 * PART_S, may_survey_again: true };
		if (host.differs !== undefined) return { ...rest, verdict: 'different', size: 'changed', label: 'Different at the End of the Run', message: 'The closing survey does not match the opening one. A low-level survey later will show whether it recovers.', reading: 24, surveys: 3, after_s: 2 * PART_S, may_survey_again: true };
		return { ...rest, verdict: 'current', size: null, label: 'Unchanged by This Run', message: 'The closing survey matches the opening one.', reading: 1.6, surveys: 1, after_s: 0, may_survey_again: false };
	}

	/** A survey taken again has ended, or was stopped before it was measured. */
	function againDone(measured: boolean) {
		if (timer) clearInterval(timer);
		timer = null;
		const r = run as FinderRun;
		const c = r.closing as FinderClosing;
		const still = c.again.filter((a) => a.verdict === 'different').length < (host.differs ?? 0);
		const said = !measured
			? { verdict: 'not_measured' as const, size: null, label: 'Not Measured', message: 'The survey 1 min after the run was not measured. It was stopped.', reading: null }
			: still
				? { verdict: 'different' as const, size: 'drifted' as const, label: 'Still Different After 1 min', message: 'A survey taken 1 min after the run does not match the opening one.', reading: 8 }
				: { verdict: 'current' as const, size: null, label: 'Came Back After 1 min', message: 'A survey taken 1 min after the run matches the opening one.', reading: 2 };
		const back = measured && !still;
		const again = [...c.again, { ...said, stage_db: 0, set_aside: [], started_unix: Date.now() / 1000, since_run_s: 40, time_s: measured ? PART_S : 0, ceiling_s: measured ? 0.02 : 0, ...by }];
		const { verdict, size, label, message, reading, stage_db, set_aside } = c;
		const closing: FinderClosing = { ...c, again, ...(back ? { verdict: 'came_back' as const, size: null, label: said.label, message: said.message, reading: 2, stage_db: 0, original: { verdict, size, label, message, reading, stage_db, set_aside }, may_survey_again: false } : {}) };
		const ceiling_s = round(r.exposure.ceiling_s + (measured ? 0.02 : 0));
		say('survey_again', said.message);
		update({ state: 'finished', part: null, closing, exposure: { ...r.exposure, ceiling_s } });
	}
	let by = { by: '', seat: '' };

	/** The part in hand has ended: what it left, then the next one. */
	function partDone() {
		const r = run as FinderRun;
		const part = queue.shift() as FinderPart;
		const at_unix = Date.now() / 1000;
		if (part === 'closing_survey' && overLimit) {
			overLimit = false;
			if (timer) clearInterval(timer);
			timer = null;
			queue = [part];
			return update({ state: 'held', hold: { what: 'survey_over_limit', message: 'A survey ran into a response limit. The drives are at zero until a person releases the run.', reasons: ['Gauge 1 read 4.0 dB over its limit at 143.00 Hz.'], part, since_unix: at_unix, actions: ['continue'] } });
		}
		if (part === 'climb') {
			const levels = levelsOf(r);
			const b = burst(levels[r.bursts.length]);
			const driven_s = r.progress.driven_s + PART_S;
			const ceiling_s = round(r.exposure.ceiling_s + b.ceiling_s);
			const more = levels[b.n] ?? null;
			run = { ...r, playing: null, upcoming: upcoming(r.plan, b.n), bursts: [...r.bursts, b], progress: { ...r.progress, next_db: more, levels_done: b.n, driven_s, left_s: r.progress.left_s - PART_S }, exposure: { ...r.exposure, driven_s, ceiling_s, left_s: round((r.exposure.budget_s ?? 0) - ceiling_s), highest: b.controls.map((c) => ({ channel: c.channel, rms: c.measured_rms ?? 0 })) } };
			say('burst', `burst ${b.n}: ${b.outcome.message} ${b.verdict?.label}.`);
			const what = host.abruptAt === b.n ? (host.holdWhat ?? 'abrupt') : null;
			if (what) {
				if (timer) clearInterval(timer);
				timer = null;
				queue = [more === null || endsClimb(what) ? 'closing_survey' : 'climb'];
				if (endsClimb(what)) [outcome, endedBy] = ['climb_ended', what];
				const said = { abrupt: 'The last step was abrupt.', not_judged: 'The last step could not be judged.', far_over: 'A burst read far over a response limit.', limit_gauge: 'A limit gauge fell far under its prediction.', control_gauge: 'A control gauge fell far under its prediction.' }[what];
				return update({ state: 'held', hold: { what, message: `${said} The drives are at zero until a person releases the run.`, reasons: what === 'far_over' ? ['Gauge 1 read 7.5 dB over its limit at 143.00 Hz, over 2 frames at the level asked for.'] : what === 'control_gauge' ? ['Control gauge 1 read 20 dB under what the levels before predict.'] : (b.verdict?.reasons ?? []), part: 'climb', since_unix: at_unix, actions: ['continue', 'end_climb'] } });
			}
			queue = [more === null ? 'closing_survey' : 'climb'];
		} else if (part !== 'noise') {
			run = { ...r, surveys: [...r.surveys, { part, started_unix: at_unix, time_s: PART_S, ceiling_s: 0.02, stage_db: part === 'closing_survey' ? (host.closingStageDb ?? 0) : 0 }], progress: { ...r.progress, driven_s: r.progress.driven_s + PART_S, left_s: Math.max(0, r.progress.left_s - PART_S) }, ...(part === 'opening_survey_2' ? { repeat: { reading: 1.5, noise: 1.25, current_below: 5, changed_above: 10 } } : {}), ...(part === 'closing_survey' ? { closing: closingOf() } : {}) };
		}
		if (part === 'opening_survey_1' && host.failsAs) return finish('failed', 'The run could not go on: The gauges do not follow the drives.', null, true, host.failsAs);
		if (!queue.length) return finish(outcome, outcome === 'completed' ? 'The climb reached its ceiling.' : 'The climb was ended at a hold.', null, false, outcome === 'completed' ? null : endedBy);
		clock = 0;
		run = { ...(run as FinderRun), part: queue[0] };
		if (run.surveys.length >= 2) run = { ...run, plan: predicted(run) };
		// the state between two bursts carries the prediction of the one about to play
		if (queue[0] === 'climb') update({ next: predictionOf(run, levelsOf(run)[run.bursts.length]) });
		update({ next: null, playing: playingOf(run), upcoming: upcoming(run.plan, run.bursts.length + (queue[0] === 'climb' ? 1 : 0)) });
	}
	const endsClimb = (what: FinderHoldWhat): what is 'far_over' | 'limit_gauge' | 'control_gauge' => what === 'far_over' || what === 'limit_gauge' || what === 'control_gauge';
	const recordable = () => {
		if (host.noRegister) refuse('model_hold_not_recorded', "The service's register of holds cannot be written.");
	};
	let outcome: 'completed' | 'climb_ended' = 'completed';
	let endedBy: FinderEndReason = 'ended_at_hold';

	function play() {
		clock = 0;
		timer = setInterval(() => {
			clock += (TICK_MS / 1000) * host.speed;
			if (clock < PART_S) {
				const now = run && playingOf(run);
				if (now && now.stage !== run?.playing?.stage) update({ playing: now });
				return;
			}
			clock = 0;
			partDone();
		}, TICK_MS);
	}

	const need = (verb: string, from: FinderRun['state']): FinderRun => {
		if (!run) refuse('not_configured', 'No Model Finder run is configured.');
		if (run?.state !== from) refuse('wrong_state', `${verb} is taken when the run is ${from}; it is ${run?.state}.`);
		return run as FinderRun;
	};
	const person = (conn: MockConnection) => {
		if (host.isAgent?.(conn)) refuse('person_only', 'Only a person can do this.');
	};
	const reasonOf = (params: Record<string, unknown>): string => (typeof params.reason === 'string' && params.reason.trim() ? params.reason : bad('reason', 'Give a reason.'));
	const change = (params: Record<string, unknown>, conn: MockConnection): FinderChanged => ({ by: host.clientName(conn), reason: reasonOf(params), at_unix: Date.now() / 1000 });
	/** The person who gives their word: the name they typed, beside the seat's, which does not do alone. */
	const signed = (params: Record<string, unknown>, conn: MockConnection): { by: string; seat: string } => {
		const by = typeof params.operator === 'string' ? params.operator.trim() : '';
		if (!by) refuse('no_name', "Say who you are: type your own name, in letters that can be read. The seat's name does not do.");
		return { by, seat: host.clientName(conn) };
	};
	const state = (): FinderState => run ?? { run_id: null, state: 'none' };

	return {
		isLive,
		liveId: () => (isLive() ? (run?.run_id ?? null) : null),
		seatExpired: () => {
			if (run?.end && isLive()) againDone(false);
			else if (run && isLive()) finish('safe_stop', 'Nobody held control, so the drives were ramped down.', null);
		},
		methods: {
			'model_finder.configure': (params, conn) => {
				const c = params.config as FinderConfig;
				if (!c?.channels || !c.series) bad('config', 'A configuration is needed.');
				if (c.series.some((s) => !s.reference)) bad('config.series[0].reference', 'A test has a reference.');
				const said = judge(c);
				if (params.dry_run === true) return { check: said };
				host.own(conn);
				if (isLive()) refuse('run_active', 'A run is live.');
				if (!said.ok) refuse('config_invalid', 'The configuration has errors.', said as unknown as Record<string, unknown>);
				[config, check, log] = [c, said, []];
				run = fresh(said.plan as FinderPlan);
				send();
				return { state: run, check: said };
			},
			'model_finder.validate': (params) => ({ check: params.config ? judge(params.config as FinderConfig) : check }),
			'model_finder.config': () => ({ run_id: run?.run_id ?? null, config, check }),
			'model_finder.set_ceiling': (params, conn) => {
				host.own(conn);
				person(conn);
				const percent = Number(params.ceiling_percent);
				if (!(percent > 0 && percent <= 100)) bad('ceiling_percent', 'A ceiling is above 0 and at most 100 percent.');
				if (run?.ceiling.typed && isLive() && 'operator' in params) {
					const was = run.ceiling.typed;
					const { reason, at_unix } = change(params, conn);
					if (percent > was.given[was.given.length - 1].percent) refuse('ceiling_raise', 'The ceiling is not raised once the run is armed.');
					update({ ceiling: { ...run.ceiling, typed: { ...was, given: [...was.given, { percent, ...signed(params, conn), reason, at_unix }] } } });
					return { state: run, check };
				}
				const r = need('set_ceiling', 'configured');
				const changed = change(params, conn);
				const name = 'operator' in params ? signed(params, conn) : null;
				const plan = planOf(config as FinderConfig, percent);
				const typed = name && { for: { design: r.identity.design.name, part_number: r.identity.design.part_number ?? null, unit: r.identity.unit?.serial ?? null, setup_sha256: `sha256:${'0'.repeat(64)}` }, given: [{ percent, ...name, reason: changed.reason, at_unix: changed.at_unix }], highest_percent: null };
				update({ plan, ceiling: { ...(r.ceiling.needed && { needed: true }), percent, changed, ...(typed && { typed }) }, progress: { ...r.progress, left_s: plan.time_s } });
				return { state: run, check };
			},
			'model_finder.set_protection': (params, conn) => {
				host.own(conn);
				person(conn);
				const r = need('set_protection', 'configured');
				const id = params.protection as FinderProtectionId;
				update({ protections: { ...r.protections, [id]: { ...r.protections[id], on: params.on === true, changed: change(params, conn) } } });
				return { state: run, check };
			},
			'model_finder.arm': (_params, conn) => {
				host.own(conn);
				simOnly();
				const r = need('arm', 'configured');
				if (r.ceiling.needed && !r.ceiling.typed) refuse('ceiling_not_typed', 'No ceiling has been typed for this article.');
				if (host.otherRun()) refuse('run_active', 'Another run is live.');
				recordable();
				update({ state: 'armed', record: { folder: host.recordFolder(r.run_id), streams: config?.record?.streams ?? true, problem: null } });
				return run;
			},
			'model_finder.start': (_params, conn) => {
				host.own(conn);
				simOnly();
				need('start', 'armed');
				recordable();
				outcome = 'completed';
				queue = ['noise', 'opening_survey_1', 'opening_survey_2', 'climb'];
				update({ state: 'running', part: 'noise', clock: { ...(run as FinderRun).clock, started_unix: Date.now() / 1000 } });
				if (leftOpen) {
					leftOpen = false;
					update({ state: 'held', hold: { what: 'earlier_hold', message: 'An earlier run on these channels was held and no person has acknowledged it. Nothing is driven until a person releases this run.', reasons: ["An earlier hold still awaits a person's acknowledgment: the Model Finder run 7d2b8a5c on serial 0007 was held because the last step was abrupt."], part: 'noise', since_unix: Date.now() / 1000, actions: ['continue'] } });
				} else play();
				return run;
			},
			'model_finder.release': (params, conn) => {
				host.own(conn);
				person(conn);
				const r = need('release', 'held');
				const action = params.action as FinderReleaseAction;
				if (!r.hold?.actions.includes(action)) refuse('wrong_state', 'The hold does not take that.');
				const reason = reasonOf(params);
				const who = signed(params, conn);
				recordable();
				if (action === 'end_climb') {
					queue = ['closing_survey'];
					[outcome, endedBy] = ['climb_ended', endsClimb(r.hold.what) ? r.hold.what : 'ended_at_hold'];
				}
				say('operator', `released with ${action}: ${reason}`);
				clock = 0;
				const on = { ...(run as FinderRun), state: 'running' as const, part: queue[0] };
				const released = [...r.released, { hold: r.hold.what, asked_db: r.bursts.at(-1)?.asked_db ?? null, action, reason, ...who, at_unix: Date.now() / 1000 }];
				update({ state: 'running', hold: null, released, part: queue[0], playing: playingOf(on), upcoming: queue[0] === 'climb' ? upcoming(on.plan, on.bursts.length + 1) : [] });
				play();
				return run;
			},
			'model_finder.survey_again': (params, conn) => {
				host.own(conn);
				person(conn);
				simOnly();
				const r = need('survey_again', 'finished');
				if (!r.closing?.may_survey_again) refuse('nothing_to_survey', 'This run has nothing to survey again.');
				const who = signed(params, conn);
				recordable();
				by = who;
				update({ state: 'starting', part: null });
				clock = 0;
				update({ state: 'running', part: 'survey_again' });
				timer = setInterval(() => {
					clock += (TICK_MS / 1000) * host.speed;
					if (clock >= PART_S) againDone(true);
				}, TICK_MS);
				return run;
			},
			'model_finder.stop': (_params, conn) => {
				if (run?.end && isLive()) againDone(false);
				else if (run && isLive()) finish('operator_stop', 'The run was stopped.', host.clientName(conn));
				return state();
			},
			'model_finder.abort': (_params, conn) => {
				if (run?.end && isLive()) againDone(false);
				else if (run && isLive()) finish('aborted', 'The run was aborted.', host.clientName(conn), true);
				return state();
			},
			'model_finder.reset': (_params, conn) => {
				host.own(conn);
				if (isLive()) refuse('run_active', 'A run is live.');
				if (!run || !check?.plan) refuse('not_configured', 'No Model Finder run is configured.');
				log = [];
				run = fresh((check as FinderCheck).plan as FinderPlan);
				send();
				return run;
			},
			'model_finder.clear': (_params, conn) => {
				host.own(conn);
				if (isLive()) refuse('run_active', 'A run is live.');
				[run, config, check, log] = [null, null, null, []];
				send();
				return state();
			},
			'model_finder.status': () => state(),
			'model_finder.log': (params) => ({ entries: log.filter((e) => e.seq >= Number(params.since ?? 0)), next: log.length }),
			'model_finder.frf': (params) => {
				if (!run?.surveys.length) refuse('nothing_measured', 'Nothing is measured yet.');
				const r = run as FinderRun;
				const frequency_hz = Array.from({ length: 120 }, (_, i) => 20 + 8 * i);
				const levels = [null, ...r.bursts.map((b) => b.asked_db)].map((level_db, level) => {
					const f0 = 143 - level;
					const mag = frequency_hz.map((f) => 1 / Math.hypot(1 - (f / f0) ** 2, (0.05 * f) / f0));
					return { level, level_db, magnitude: mag, phase_deg: frequency_hz.map((f) => (-180 / Math.PI) * Math.atan2((0.05 * f) / f0, 1 - (f / f0) ** 2)), coherence: frequency_hz.map(() => 0.99), singular_values: r.plan.drives.map((_, k) => mag.map((m) => m / (k + 1))) };
				});
				return { run_id: r.run_id, gauge: params.gauge, drive: params.drive, unit: 'g/V', frequency_hz, levels, surveys: r.surveys.slice(1).map(({ part }) => ({ part: part as 'closing_survey', magnitude: levels[0].magnitude.map((m) => 1.01 * m), phase_deg: levels[0].phase_deg, coherence: levels[0].coherence, singular_values: levels[0].singular_values })) };
			},
			'model_finder.frf_matrix': (params) => {
				if (!run?.surveys.length) refuse('nothing_measured', 'Nothing is measured yet.');
				const r = run as FinderRun;
				const frequency_hz = Array.from({ length: 60 }, (_, i) => 20 + 16 * i);
				const have = [null, ...r.bursts.map((b) => b.asked_db)];
				const asked = (params.levels as number[] | undefined) ?? have.map((_, i) => i);
				if (asked.some((l) => have[l] === undefined)) refuse('no_such_level', 'That level is not measured.');
				return { run_id: r.run_id, gauges: r.plan.gauges.map((g) => ({ channel: g.channel, unit: `${g.unit}/V` })), drives: r.plan.drives.map((d) => d.channel), frequency_hz, lines_per_point: 4, levels: asked.map((level) => ({ level, level_db: have[level], magnitude: r.plan.gauges.map((_, g) => r.plan.drives.map((_, d) => frequency_hz.map((f) => (g === d ? 1 : 0.2) / Math.hypot(1 - (f / (143 - level)) ** 2, 0.05)))) })) };
			},
			'model_finder.live': (params) => {
				if (!run) return refuse('not_configured', 'No Model Finder run is configured.');
				const r = run;
				const g = r.plan.gauges.find((x) => x.channel === params.gauge);
				if (!g) return refuse('no_such_channel', `Channel ${params.gauge} is not a gauge of the run.`);
				const p = r.playing ?? r.next;
				const survey = r.state === 'running' && !!r.part?.includes('survey');
				const what = r.playing ? 'burst' : r.next ? 'next_burst' : survey ? 'survey' : 'nothing';
				const frequency_hz = Array.from({ length: 120 }, (_, i) => 20 + 8 * i);
				const level = p ? amplitude(p.response_db + (r.playing ? STAGES[r.playing.stage] : 0)) ** 2 * 0.001 : 1e-5;
				return { run_id: r.run_id, gauge: g.channel, unit: 'g²/Hz', what, part: r.part, asked_db: p?.asked_db ?? null, kind: p?.kind ?? null, stage_db: r.playing ? STAGES[r.playing.stage] : null, frames: r.playing || survey ? 4 : 0, frequency_hz, asked: p && g.role === 'control' ? frequency_hz.map(() => level) : null, predicted: p ? frequency_hz.map(() => level) : null, measured: r.playing || survey ? frequency_hz.map((_, i) => level * (1 + 0.2 * Math.sin(i))) : null, limit: g.role === 'monitor' ? null : frequency_hz.map(() => 0.004), worst: r.playing ? { over_db: -7.5, channel: g.channel, hz: 143 } : null };
			},
			'model_finder.burst': (params) => {
				const b = run?.bursts.find((x) => x.n === params.burst);
				if (!run || !b) return refuse('no_such_burst', `There is no burst ${params.burst}.`);
				const g = run.plan.gauges.find((x) => x.channel === params.gauge);
				if (!g) return refuse('no_such_channel', `Channel ${params.gauge} is not a gauge of the run.`);
				const frequency_hz = Array.from({ length: 120 }, (_, i) => 20 + 8 * i);
				const level = amplitude(b.response_db) ** 2 * 0.001;
				return { run_id: run.run_id, burst: b.n, gauge: g.channel, unit: 'g²/Hz', frequency_hz, asked: g.role === 'control' ? frequency_hz.map(() => level) : null, predicted: frequency_hz.map(() => level), measured: frequency_hz.map((_, i) => level * (1 + 0.2 * Math.sin(i))), limit: g.role === 'monitor' ? null : frequency_hz.map(() => 0.004), drives: run.plan.drives.map((d) => ({ channel: d.channel, psd: frequency_hz.map(() => 0.001) })) };
			}
		}
	};
}
