/**
 * What a person chooses for a series before there is one (docs/series.md, "Building a Series"):
 * the tests in order with their setups, what passes each, the terms and the limits. The control
 * service makes the series from it (`series.build`); the same thing is the file a person saves.
 *
 * Every term starts at its cautious value. What only a person can know (who answers for the
 * limits, a specification's revision, the article model) starts empty and is asked for.
 */

import type { SeriesModelEntry, SeriesPlan, SeriesPlanConditions, SeriesPlanTest } from '$lib/protocol/series';
import { formatNumber } from '$lib/viz/format';
import type { SetupOrigin, TestSetupObject } from '../setupFiles/setupFile';
import { obj, str } from './seriesWords';

export const PLAN_FORMAT = 'hertzforge-series-plan/1';
const KEY = 'hertzforge.acquire.series.plan.v1';
/** A plan holds its setups whole; a file larger than this is no plan. */
const LARGEST = 50_000_000;

export interface PlanTest {
	/** For the list on the screen only. */
	id: number;
	name: string;
	specification: string;
	revision: string;
	/** The specification's object that the test was filled from, and the name and revision it belongs to: another one typed is another specification. */
	source: { sha256: string; name: string; revision: string } | null;
	setup: Record<string, unknown>;
	start: 'compare' | 'step' | 'at_level';
	/** As typed; empty is not asked for. */
	lines: string;
	time: string;
	seconds: string;
	over: string;
	alarms: 'none' | 'recorded';
	note: string;
}

interface Draft {
	name: string;
	notes: string;
	model: { path: string; content_hash: string } | null;
	unit: string;
	by: string;
	basis: string;
	two_people: 'required' | 'not_required';
	response: string;
	drive: string;
	on_drifted: 'person' | 'step';
	on_compared: 'person' | 'step';
	tests: PlanTest[];
}

const EMPTY = (): Draft => ({
	name: '',
	notes: '',
	model: null,
	unit: '',
	by: '',
	basis: '',
	two_people: 'required',
	response: '70',
	drive: '80',
	on_drifted: 'person',
	on_compared: 'person',
	tests: []
});

/** A number as typed, or null when it is none. */
export const typed = (text: string): number | null => (text.trim() !== '' && Number.isFinite(Number(text)) ? Number(text) : null);

/** A test's setup in one line, and what keeps it out of a series. */
export function setupWords(setup: Record<string, unknown>): { words: string; problem: string | null } {
	const s = obj(setup.schedule);
	const levels = (Array.isArray(s.levels) ? s.levels : []).map((l) => Number(obj(l).db));
	const full = Number(s.full_level_s ?? 0);
	const channels = obj(setup.channels);
	const count = (v: unknown, one: string) => {
		const n = Array.isArray(v) ? v.length : 0;
		return `${n} ${one}${n === 1 ? '' : 's'}`;
	};
	const words = [
		str(setup.title) || 'No title',
		`${count(channels.controls, 'control')}, ${count(channels.drives, 'drive')}`,
		levels.length ? `${levels.length === 1 ? 'one level' : `${levels.length} levels from ${levels[0]} dB`}, ${formatNumber(full, 4)} s at full level` : 'no levels'
	].join('. ');
	if (s.mode !== 'auto') return { words, problem: 'A person steps its levels. A series runs its levels by itself: set the schedule to Automatic on the MIMO Random screen.' };
	if (!(full > 0)) return { words, problem: 'It states no time at full level. Set one on the MIMO Random screen: a test in a series ends by itself.' };
	return { words, problem: null };
}

/** The members a plan has, by where they are: one that is not here is not understood. */
const MEMBERS: Record<string, readonly string[]> = {
	'the plan': ['format', 'name', 'notes', 'model', 'unit', 'policy', 'on_drifted', 'on_compared', 'tests'],
	'its model': ['path', 'content_hash'],
	'its limits': ['by', 'basis', 'two_people', 'response_percent', 'drive_percent'],
	'a test': ['name', 'module', 'specification', 'setup', 'start_mode', 'conditions', 'note'],
	"a test's specification": ['name', 'revision', 'sha256'],
	"a test's pass conditions": ['lines_percent', 'time_percent', 'full_level_s', 'limit_over_db', 'alarms']
};

function unknown(where: string, v: unknown): string[] {
	return Object.keys(obj(v))
		.filter((k) => !MEMBERS[where].includes(k))
		.map((k) => `"${k}" in ${where}`);
}

const one = <T extends string>(v: unknown, of: readonly T[], what: string): T => {
	if (v === undefined || v === null) return of[0];
	if (!of.includes(v as T)) throw new Error(`${what} is ${of.map((x) => `"${x}"`).join(' or ')}, not ${JSON.stringify(v)}.`);
	return v as T;
};
const number = (v: unknown, none: string): string => (typeof v === 'number' ? String(v) : none);

/** A saved plan's text as a draft. Throws in words. */
export function readPlan(text: string, id: () => number): Draft {
	if (text.length > LARGEST) throw new Error('The file is too large to be a plan.');
	let raw: unknown;
	try {
		raw = JSON.parse(text);
	} catch {
		throw new Error('The file is not a series plan: it is not JSON.');
	}
	const p = obj(raw);
	if (p.format !== PLAN_FORMAT) throw new Error(`The file is not a series plan: it does not say ${PLAN_FORMAT}.`);
	const tests = Array.isArray(p.tests) ? p.tests.map(obj) : [];
	const strange = [
		...unknown('the plan', p),
		...unknown('its model', p.model),
		...unknown('its limits', p.policy),
		...tests.flatMap((t) => [...unknown('a test', t), ...unknown("a test's specification", t.specification), ...unknown("a test's pass conditions", t.conditions)])
	];
	// A member left out here would be left out of what is signed, with nobody told.
	if (strange.length) throw new Error(`The plan holds what this version does not know: ${[...new Set(strange)].join(', ')}.`);
	const other = tests.find((t) => t.module !== 'mimo_random');
	if (other) throw new Error(`${str(other.name) || 'A test'} is a ${str(other.module) || 'nameless'} test. A series runs MIMO Random tests.`);
	const policy = obj(p.policy);
	const model = obj(p.model);
	return {
		name: str(p.name),
		notes: str(p.notes),
		model: str(model.content_hash) ? { path: str(model.path), content_hash: str(model.content_hash) } : null,
		unit: str(p.unit),
		by: str(policy.by),
		basis: str(policy.basis),
		two_people: one(policy.two_people, ['required', 'not_required'], 'two_people'),
		response: number(policy.response_percent, '70'),
		drive: number(policy.drive_percent, '80'),
		on_drifted: one(p.on_drifted, ['person', 'step'], 'on_drifted'),
		on_compared: one(p.on_compared, ['person', 'step'], 'on_compared'),
		tests: tests.map((t) => {
			const spec = obj(t.specification);
			const c = obj(t.conditions);
			return {
				id: id(),
				name: str(t.name),
				specification: str(spec.name),
				revision: str(spec.revision),
				source: str(spec.sha256) ? { sha256: str(spec.sha256), name: str(spec.name).trim(), revision: str(spec.revision).trim() } : null,
				setup: obj(t.setup),
				start: one(t.start_mode, ['step', 'compare', 'at_level'], 'start_mode'),
				lines: number(c.lines_percent, '100'),
				time: number(c.time_percent, ''),
				seconds: number(c.full_level_s, ''),
				over: number(c.limit_over_db, '0'),
				alarms: one(c.alarms, ['recorded', 'none'], 'alarms'),
				note: str(t.note)
			};
		})
	};
}

/** What a field is asked to hold, when it does not. */
function range(text: string, low: number, high: number, what: string, open = true): string | null {
	const v = typed(text);
	return v !== null && (open ? v > low : v >= low) && v <= high ? null : what;
}

export class SeriesPlanDraft {
	draft = $state<Draft>(EMPTY());
	/** What the last act came to. */
	note = $state<{ tone: 'pass' | 'warn'; text: string } | null>(null);
	private next = 1;

	constructor(private readonly local: Storage | null) {
		try {
			const kept = local?.getItem(KEY);
			if (kept) this.draft = readPlan(kept, () => this.next++);
		} catch {
			/* a draft that does not read is no draft */
		}
	}

	/** Kept for a reload. A plan too large for the page's storage is kept while the page is open. */
	keep(): void {
		try {
			this.local?.setItem(KEY, JSON.stringify(this.wire()));
		} catch {
			/* storage refused */
		}
	}

	get empty(): boolean {
		return this.draft.tests.length === 0 && !this.draft.name.trim();
	}

	clear(): void {
		this.draft = EMPTY();
		this.note = null;
	}

	/** A name no other test has. */
	private free(name: string): string {
		const taken = new Set(this.draft.tests.map((t) => t.name.trim()));
		// A copy of a copy counts on: "Life (2)" gives "Life (3)".
		const first = name.replace(/ \(\d+\)$/, '');
		let out = name;
		for (let n = 2; taken.has(out); n++) out = `${first} (${n})`;
		return out;
	}

	/** Add a test from a setup. The specification it was filled from is its own, with the revision it was issued as; any other revision is asked for. */
	add(name: string, setup: Record<string, unknown>, origin: SetupOrigin): void {
		const from = origin.kind === 'seed' ? origin : null;
		// A setup saved or run since it was filled names its specification in the document it is to.
		const named = from ? null : /^(.+), revision (\S+)$/.exec(str(obj(setup.specification).document).trim());
		const issued = str(from?.issued?.revision) || (named?.[2] ?? '');
		const called = (from && issued && str(from.issued?.specification)) || from?.object || named?.[1];
		const title = name.trim() || str(setup.title) || 'Test';
		this.draft.tests.push({
			id: this.next++,
			name: this.free(title),
			specification: called ?? title,
			revision: issued,
			// A revision that is not known is the person's to type.
			source: from?.checksum && called ? { sha256: from.checksum, name: called, revision: issued } : null,
			setup,
			start: 'step',
			lines: '100',
			time: '',
			seconds: '',
			over: '0',
			alarms: 'none',
			note: ''
		});
		this.note = { tone: 'pass', text: `${this.draft.tests.at(-1)!.name} was added as test ${this.draft.tests.length}.` };
	}

	addSaved(name: string, object: TestSetupObject): void {
		this.add(name, object.config, object.origin);
	}

	copy(i: number): void {
		const t = $state.snapshot(this.draft.tests[i]) as PlanTest;
		this.draft.tests.splice(i + 1, 0, { ...t, id: this.next++, name: this.free(t.name), source: t.source && { ...t.source, revision: t.source.revision || t.revision.trim() } });
	}

	move(i: number, by: -1 | 1): void {
		const j = i + by;
		if (j < 0 || j >= this.draft.tests.length) return;
		const [t] = this.draft.tests.splice(i, 1);
		this.draft.tests.splice(j, 0, t);
	}

	remove(i: number): void {
		const [t] = this.draft.tests.splice(i, 1);
		this.note = { tone: 'pass', text: `${t.name || 'The test'} was taken out of the plan.` };
	}

	choose(model: SeriesModelEntry | null): void {
		this.draft.model = model ? { path: model.path, content_hash: model.content_hash } : null;
		this.draft.unit = model?.unit ?? '';
	}

	/** What is still wanted, in the order of the screen. */
	readonly wants = $derived.by<string[]>(() => {
		const d = this.draft;
		const out: string[] = [];
		const need = (ok: boolean, words: string) => void (ok || out.push(words));
		need(!!d.name.trim(), 'Name the series.');
		need(!!d.model, 'Choose the article model.');
		need(!d.model || !!d.unit.trim(), 'Give the serial number of the unit on the table.');
		need(d.tests.length > 0, 'Add at least one test.');
		const names = d.tests.map((t) => t.name.trim());
		d.tests.forEach((t, i) => {
			const who = t.name.trim() || `Test ${i + 1}`;
			const say = (w: string | null) => void (w && out.push(`${who}: ${w}`));
			say(t.name.trim() ? null : 'give it a name.');
			say(t.name.trim() && names.indexOf(t.name.trim()) !== i ? 'another test has this name.' : null);
			say(t.specification.trim() ? null : 'name its specification.');
			say(t.revision.trim() ? null : "give its specification's revision.");
			const p = setupWords(t.setup).problem;
			say(p && p[0].toLowerCase() + p.slice(1));
			say(range(t.lines, 0, 100, 'the lines inside the alarm lines are over 0 and at most 100 percent.'));
			say(t.time.trim() ? range(t.time, 0, 100, 'the share of the time is over 0 and at most 100 percent.') : null);
			say(t.seconds.trim() ? range(t.seconds, 0, Infinity, 'the least time at full level is over 0 seconds.') : null);
			say(range(t.over, 0, 6, 'a limit gauge may read 0 to 6 dB over its limit.', false));
		});
		const share = (text: string, what: string) => need(!range(text, 0, 100, what), `The limit on the ${what} is over 0 and at most 100 percent.`);
		share(d.response, 'predicted response');
		share(d.drive, 'predicted drive');
		need(!!d.by.trim(), 'Name who answers for the limits.');
		return out;
	});

	/** Nothing but the series' own name is wanted. */
	get named(): boolean {
		return this.wants.length === (this.draft.name.trim() ? 0 : 1);
	}

	/** The plan as the control service takes it and as a file holds it. */
	wire(): SeriesPlan {
		const d = $state.snapshot(this.draft) as Draft;
		return {
			format: PLAN_FORMAT,
			name: d.name.trim(),
			notes: d.notes,
			model: d.model ?? { path: '', content_hash: '' },
			unit: d.unit.trim() || null,
			policy: { by: d.by.trim(), basis: d.basis.trim(), two_people: d.two_people, response_percent: typed(d.response), drive_percent: typed(d.drive) },
			on_drifted: d.on_drifted,
			on_compared: d.on_compared,
			tests: d.tests.map(testWire)
		};
	}

	/** Take a saved plan's text. What is on the screen stays when it cannot be read. */
	read(text: string, from: string): boolean {
		try {
			this.draft = readPlan(text, () => this.next++);
			this.note = { tone: 'pass', text: `The plan was loaded from ${from}.` };
			return true;
		} catch (err) {
			this.note = { tone: 'warn', text: `${from} was not loaded. ${err instanceof Error ? err.message : String(err)}` };
			return false;
		}
	}
}

/** The hash of the specification a test names, while it still names the one the hash is of. */
function hashOf(t: PlanTest): string | null {
	const s = t.source;
	return s && s.name === t.specification.trim() && (!s.revision || s.revision === t.revision.trim()) ? s.sha256 : null;
}

function testWire(t: PlanTest): SeriesPlanTest {
	const conditions: SeriesPlanConditions = { alarms: t.alarms };
	const put = (k: 'lines_percent' | 'time_percent' | 'full_level_s' | 'limit_over_db', text: string) => {
		const v = typed(text);
		if (v !== null) conditions[k] = v;
	};
	put('lines_percent', t.lines);
	put('time_percent', t.time);
	put('full_level_s', t.seconds);
	put('limit_over_db', t.over);
	return {
		name: t.name.trim(),
		module: 'mimo_random',
		specification: { name: t.specification.trim(), revision: t.revision.trim(), sha256: hashOf(t) },
		setup: t.setup,
		start_mode: t.start,
		conditions,
		note: t.note
	};
}
