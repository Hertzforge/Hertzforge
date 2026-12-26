/**
 * Where a series is inside its step, and about how long is left: the level of the test under way
 * and its time from the run's own status, the rest from the times each setup asks for. Pure.
 */
import type { MimoStatus } from '$lib/protocol/mimo';
import type { SeriesLevel, SeriesStatus, SeriesStepKind } from '$lib/protocol/series';
import { formatNumber } from '$lib/viz/format';

type Run = Pick<MimoStatus, 'run_id' | 'state' | 'phase' | 'level_db' | 'remaining_at_level_s' | 'at_level_s' | 'alarm' | 'control_error_db'> & { model?: MimoStatus['model'] };

/** Seconds as a person says them. */
export function span(s: number): string {
	if (s < 90) return `${Math.max(0, Math.round(s))} s`;
	const min = Math.round(s / 60);
	return min < 90 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

const sum = (levels: readonly SeriesLevel[]) => levels.reduce((a, [, s]) => a + (s ?? 0), 0);

/** The place of `db` in a schedule. */
const placeOf = (levels: readonly SeriesLevel[], db: number | null) => (db === null ? -1 : levels.findIndex(([l]) => Math.abs(l - db) < 0.05));

/** What is left at level `i`. The service says it at full level only. */
function atLevel(levels: readonly SeriesLevel[], i: number, run: Run): number | null {
	if (run.remaining_at_level_s !== null) return run.remaining_at_level_s;
	const whole = levels[i][1];
	return whole === null ? null : Math.max(0, whole - (run.at_level_s ?? 0));
}

/** What is left of the test under way: at this level, and at those after it. */
function rest(levels: readonly SeriesLevel[], run: Run | null): number {
	const i = placeOf(levels, run?.level_db ?? null);
	if (!run || i < 0) return sum(levels);
	return (atLevel(levels, i, run) ?? 0) + sum(levels.slice(i + 1));
}

/** What is left of the check under way: its burst says so while it plays. */
const checkLeft = (status: SeriesStatus, run: Run | null) => Math.min(status.check_s, run?.model?.playing?.seconds_left ?? status.check_s);

/** Seconds until the series' last check ends, by its setups; null when one is not known. */
export function left(status: SeriesStatus, run: Run | null): number | null {
	let s = 0;
	for (const step of status.steps) {
		if (step.state === 'done' || step.state === 'left_out') continue;
		const test = status.tests.find((t) => t.test === step.test);
		if (step.step === 'check_before' || step.step === 'check_after') s += step.state === 'running' ? checkLeft(status, run) : status.check_s;
		else if (step.step === 'run') {
			if (!test?.levels) return null;
			s += step.state === 'running' ? rest(test.levels, run) : sum(test.levels);
		}
	}
	return s;
}

/** A schedule that waits for a person at a level takes longer than its times add up to. */
const byHand = (status: SeriesStatus) => status.tests.some((t) => t.levels?.some(([, s]) => s === null));

export interface Now {
	text: string;
	alarm: string | null;
}

/** What a step does once a stop is asked for: nothing of it says how long the series has left. */
const STOPPING: Record<SeriesStepKind, string> = {
	model: 'The article model is being read to its end, and then the series stops',
	tailor: 'The test is being tailored to its end, and then the series stops',
	sign: 'The series is stopping',
	check_before: 'The check is being stopped: its run ramps down',
	run: 'The test is being stopped: it ramps down',
	check_after: 'The check is being stopped: its run ramps down'
};

/** Whether the station's run is one that plays or holds. */
const LIVE: readonly MimoStatus['state'][] = ['armed', 'running', 'review', 'stopping'];

/** The step under way in a line, or null while the series does not run. `run` is the station's last run. */
export function nowWords(status: SeriesStatus, run: Run | null, stopping = false): Now | null {
	const step = status.step === null ? undefined : status.steps[status.step];
	if (status.state !== 'running' || !step) return null;
	const live = run !== null && LIVE.includes(run.state) ? run : null;
	// The run made for this test, once it is over: its record is read before the next step begins.
	const over = run !== null && run.state === 'finished' && run.run_id !== null && run.run_id === status.run_id;
	if (stopping || live?.state === 'stopping')
		return { text: over && step.step !== 'model' && step.step !== 'tailor' ? 'What was playing has ended, and its record is being read' : STOPPING[step.step], alarm: null };
	const whole = left(status, live);
	const series = whole === null ? '' : `; about ${span(whole)} left in the series${byHand(status) ? ', and the time a person holds a level' : ''}`;
	switch (step.step) {
		case 'model':
			return { text: `The article model is being read${series}`, alarm: null };
		case 'tailor':
			return { text: `The test is being tailored and its response predicted${series}`, alarm: null };
		case 'sign':
			return null;
		case 'check_before':
		case 'check_after':
			return { text: `Low-level check, about ${span(checkLeft(status, live))}${live?.model?.playing ? ' left' : ''}${series}`, alarm: null };
	}
	if (over) return { text: 'The test has ended, and its record is being read and judged', alarm: null };
	const levels = status.tests.find((t) => t.test === step.test)?.levels ?? null;
	const i = levels ? placeOf(levels, live?.level_db ?? null) : -1;
	if (live?.state === 'review') return { text: `The test is held before it goes on${series}`, alarm: null };
	if (live?.state !== 'running' || live.level_db === null || !levels || i < 0) return { text: `The test is starting${series}`, alarm: null };
	const here = atLevel(levels, i, live);
	const full = levels.at(-1)![1] ?? 0;
	const last = i === levels.length - 1;
	const level = live.level_db === 0 ? 'At full level' : `At ${formatNumber(live.level_db)} dB`;
	const time = here === null ? ', until a person steps it' : last ? `, ${span(here)} to run` : `, full level in ${span(rest(levels, live) - full)}, then ${span(full)} to run`;
	const worst = live.control_error_db.reduce((a, e) => (Math.abs(e) > Math.abs(a) ? e : a), 0);
	return { text: `${level}${time}${series}`, alarm: live.alarm ? `Alarm: a control is outside its alarm lines (rms error ${worst.toFixed(1)} dB)` : null };
}
