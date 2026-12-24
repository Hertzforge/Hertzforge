/**
 * Where a series is inside its step, and about how long is left: the level of the test under way
 * and its time from the run's own status, the rest from the times each setup asks for. Pure.
 */
import type { MimoStatus } from '$lib/protocol/mimo';
import type { SeriesLevel, SeriesStatus } from '$lib/protocol/series';
import { formatNumber } from '$lib/viz/format';

type Run = Pick<MimoStatus, 'state' | 'phase' | 'level_db' | 'remaining_at_level_s' | 'at_level_s' | 'alarm' | 'control_error_db'>;

/** Seconds as a person says them. */
export function span(s: number): string {
	if (s < 90) return `${Math.max(0, Math.round(s))} s`;
	const min = Math.round(s / 60);
	return min < 90 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

const sum = (levels: readonly SeriesLevel[]) => levels.reduce((a, [, s]) => a + (s ?? 0), 0);

/** The place of `db` in a schedule. */
const placeOf = (levels: readonly SeriesLevel[], db: number | null) => (db === null ? -1 : levels.findIndex(([l]) => Math.abs(l - db) < 0.05));

/** What is left of the test under way: at this level, and at those after it. */
function rest(levels: readonly SeriesLevel[], run: Run | null): number {
	const i = placeOf(levels, run?.level_db ?? null);
	if (!run || i < 0) return sum(levels);
	return (run.remaining_at_level_s ?? levels[i][1] ?? 0) + sum(levels.slice(i + 1));
}

/** Seconds until the series' last check ends, by its setups; null when one is not known. */
export function left(status: SeriesStatus, run: Run | null): number | null {
	let s = 0;
	for (const step of status.steps) {
		if (step.state === 'done' || step.state === 'left_out') continue;
		const test = status.tests.find((t) => t.test === step.test);
		if (step.step === 'check_before' || step.step === 'check_after') s += status.check_s;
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

/** The step under way in a line, or null while nothing plays. */
export function nowWords(status: SeriesStatus, run: Run | null): Now | null {
	const step = status.step === null ? undefined : status.steps[status.step];
	if (status.state !== 'running' || !step) return null;
	const whole = left(status, run);
	const series = whole === null ? '' : `; about ${span(whole)} left in the series${byHand(status) ? ', and the time a person holds a level' : ''}`;
	if (step.step === 'check_before' || step.step === 'check_after') return { text: `Low-level check, about ${span(status.check_s)}${series}`, alarm: null };
	if (step.step !== 'run') return null;
	const levels = status.tests.find((t) => t.test === step.test)?.levels ?? null;
	const i = levels ? placeOf(levels, run?.level_db ?? null) : -1;
	const live = run?.state === 'running' && run.level_db !== null;
	if (!live || !levels || i < 0) return { text: `The test is starting${series}`, alarm: null };
	const here = run.remaining_at_level_s ?? levels[i][1];
	const full = levels.at(-1)![1] ?? 0;
	const last = i === levels.length - 1;
	const level = run.level_db === 0 ? 'At full level' : `At ${formatNumber(run.level_db!)} dB`;
	const time = here === null ? ', until a person steps it' : last ? `, ${span(here)} to run` : `, full level in ${span(rest(levels, run) - full)}, then ${span(full)} to run`;
	const worst = run.control_error_db.reduce((a, e) => (Math.abs(e) > Math.abs(a) ? e : a), 0);
	return { text: `${level}${time}${series}`, alarm: run.alarm ? `Alarm: a control is outside its alarm lines (rms error ${worst.toFixed(1)} dB)` : null };
}
