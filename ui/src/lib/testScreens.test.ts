/**
 * (Rendered here, in the shell project, because the acquire folder's tests run in the runes
 * environment, which has no server render.) What every test type's screen shares: a verb that
 * cannot run stays drawn and off, and the Run Record section offers what the test keeps.
 */
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import PulseRunView from '$lib/acquire/pulse/PulseRunView.svelte';
import PulseScreen from '$lib/acquire/pulse/PulseScreen.svelte';
import MixedLevelCard from '$lib/acquire/mixed/MixedLevelCard.svelte';
import SineRunView from '$lib/acquire/sine/SineRunView.svelte';
import SineLevelCard from '$lib/acquire/sine/SineLevelCard.svelte';
import Dock from '$lib/acquire/screen/Dock.svelte';
import { defaultDock } from '$lib/acquire/screen/layout';
import PageTabs from '$lib/acquire/screen/PageTabs.svelte';
import RunRecord from '$lib/acquire/record/RunRecord.svelte';
import LevelMoves from '$lib/acquire/verbs/LevelMoves.svelte';
import SineVerbs from '$lib/acquire/verbs/SineVerbs.svelte';

const on = { visible: true, enabled: true, reason: null };
const off = (reason: string) => ({ visible: true, enabled: false, reason });
const gone = { visible: false, enabled: false, reason: null };
const tag = (body: string, testid: string) => new RegExp(`<[a-z]+[^>]*data-testid="${testid}"[^>]*>`).exec(body)?.[0] ?? null;

function sine(verbs: Record<string, unknown>): string {
	const host = { verbs: { hold: on, resume: gone, jog: gone, goto: gone, ...verbs }, busy: null, hold() {}, resume() {}, reverse() {}, jog() {}, gotoHz: async () => null };
	return render(SineVerbs, { props: { host } as never }).body;
}

describe('the verbs of a run', () => {
	it('stay drawn and off when they cannot run, and are not drawn when they do not apply', () => {
		const body = sine({ hold: off('The tone is moving.') });
		expect(tag(body, 'act-hold')).toContain('aria-disabled="true"');
		expect(tag(sine({}), 'act-hold')).toContain('aria-disabled="false"');
		expect(tag(body, 'act-resume')).toBeNull();
	});

	it('wait for a frequency before Go To runs', () => {
		expect(tag(sine({ goto: on }), 'act-goto')).toContain('aria-disabled="true"');
	});

	it('offer Reverse only on a test that has it', () => {
		expect(tag(sine({}), 'act-reverse')).toBeNull();
		expect(tag(sine({ reverse: on }), 'act-reverse')).not.toBeNull();
	});
});

it('the level moves say how far they go, and do not offer the level in force', () => {
	const body = render(LevelMoves, { props: { down: on, up: off('Already at full level.'), goto: on, downLabel: 'Down 1 dB', upLabel: 'Up 1 dB', now: -6, levels: [-12, -6, 0], at: 1, onstep() {}, ongoto() {} } }).body;
	expect(tag(body, 'act-level-down')).toContain('aria-label="Down 1 dB"');
	expect(tag(body, 'act-level-up')).toContain('aria-disabled="true"');
	expect(/<option value="1"[^>]*>/.exec(body)?.[0]).toContain('disabled');
	expect(/<option value="0"[^>]*>/.exec(body)?.[0]).not.toContain('disabled');
});

describe('the Run Record section', () => {
	const record = { operator: '', article: '', notes: '', document: '', clause: '', streams: true };
	const host = (setup: Record<string, unknown>, fieldErrors: Record<string, string[]> = {}) => ({ setup: { title: '', record, ...setup }, locked: false, fieldErrors, recordChannels: 2, recordRateHz: 1000 });
	const body = (h: unknown, more: Record<string, unknown> = {}) => render(RunRecord, { props: { host: h, ...more } as never }).body;

	it('holds the title for every test, with the name it takes while none is typed', () => {
		expect(tag(body(host({}), { titleHint: 'Half Sine, 20 g' }), 'rec-title')).toContain('placeholder="Half Sine, 20 g"');
		expect(body(host({}, { title: ['Give the test a title.'] }))).toContain('Give the test a title.');
	});

	it('offers the folder name and the kept fields only where the test takes them', () => {
		expect(tag(body(host({})), 'rec-folder')).toBeNull();
		expect(body(host({}))).not.toContain('Kept With the Run');
		const full = body(host({ capture: { run_name: 'run' }, metadata: [] }, { 'capture.run_name': ['Name the run folder.'] }));
		expect(tag(full, 'rec-folder')).not.toBeNull();
		expect(full).toContain('Name the run folder.');
		expect(full).toContain('Kept With the Run');
	});
});

it('a Sine run holding for review counts what the identification found, and its review card lists it', () => {
	const review = {
		level_db: 0, summary: '1 channel: 1 dead', counts: {}, controls: [1], basis: '',
		drive: { rms_v: 0.25, peak_v: 0.354, ceiling_v: 5, mark: 'plain', flags: [] },
		rows: [{ channel: 1, description: 'Head', control: true, limited: false, unit: 'g', snr_db: null, rms: null, peak: null, mark: 'dead', flags: ['No response to the drive. Check the gauge and its cable'] }]
	};
	const draw = (found: unknown) => {
		const run = { state: 'review', phase: 'awaiting_review', end: null, review: found };
		const sine = { now: run, run, frameOfRun: null, runConfig: null, rows: [], check: null, verbs: { hold: gone, resume: gone, jog: gone, goto: gone }, actions: new Proxy({}, { get: () => gone }), busy: null };
		const dock = defaultDock(['run', 'review']);
		const views = { dock, cards: dock.cards.map((c) => c.kind), view: null, pages: [{ id: 'p', name: 'Control' }], page: { id: 'p', name: 'Control', panels: [] }, layout: { rate: 5 }, pageKinds: [], error: null };
		return render(SineRunView, { props: { sine, views, abortKeys: 'Esc' } as never }).body;
	};
	const body = draw(review);
	expect(tag(body, 'review-found')).not.toBeNull();
	expect(body).toContain('1 channel: 1 dead. See System ID.');
	expect(body).toContain('0.354 V peak');
	expect(body).toContain('No response to the drive.');
	expect(tag(draw(undefined), 'review-found')).toBeNull();
});

it('a finding about the setup as a whole is shown over every section', () => {
	const words = createRawSnippet(() => ({ render: () => '<p>section</p>' }));
	const host = {
		run: null, frame: null, step: 'setup', section: 'record', counts: {}, locked: false, setupStatus: 'none', fieldErrors: { setup: ['The phase tables do not agree.'] }, fieldWarnings: {},
		actions: new Proxy({}, { get: () => gone }), primary: null, orphanDeadline: null, isLive: false, session: null, connected: true, isController: true, busy: null, source: null, elapsed: null,
		refusal: null, note: null, control: { url: '', detail: null }, syncError: null
	};
	const shown = (h: unknown) => render(PulseScreen, { props: { host: h, screen: { cardInView: () => false }, name: 'Sine', testid: 'sine-screen', ids: 'sine', sections: [{ id: 'record', label: 'Run Record' }], setup: words, summary: words, run: words, abortKeys: 'Esc' } as never }).body;
	expect(shown(host)).toContain('The phase tables do not agree.');
	expect(shown({ ...host, fieldErrors: {} })).not.toContain('setup-findings');
});

describe('the steps of a test that holds for its prediction', () => {
	const part = (name: string) => createRawSnippet(() => ({ render: () => `<p>the ${name}</p>` }));
	const host = (step: string, state: string, live: boolean) => ({
		run: { state, phase: '', end: null }, frame: null, step, section: 'record', counts: {}, locked: false, setupStatus: 'applied', fieldErrors: {}, fieldWarnings: {},
		actions: new Proxy({}, { get: (_, k) => (live && (k === 'stop' || k === 'abort') ? on : gone) }), primary: null, orphanDeadline: null, isLive: live, session: null, connected: true, isController: true, busy: null, source: null, elapsed: null,
		refusal: null, note: null, control: { url: '', detail: null }, syncError: null
	});
	const shown = (h: unknown, more: Record<string, unknown> = {}, inView = true) =>
		render(PulseScreen, { props: { host: h, screen: { cardInView: () => inView }, name: 'T', testid: 't', ids: 't', sections: [{ id: 'record', label: 'Run Record' }], setup: part('setup'), summary: part('summary'), run: part('run'), abortKeys: 'Esc', ...more } as never }).body;
	const predict = { predict: part('prediction') };
	const numbers = (body: string) => [...body.replace(/<!--[^]*?-->/g, '').matchAll(/<span class="n[^"]*">(\d)<\/span>(\w+)/g)].map((m) => `${m[1]} ${m[2]}`);

	it('are Setup, Predict and Run, and Setup and Run on every other test', () => {
		expect(numbers(shown(host('setup', 'configured', false), predict))).toEqual(['1 Setup', '2 Predict', '3 Run']);
		expect(numbers(shown(host('setup', 'configured', false)))).toEqual(['1 Setup', '2 Run']);
		expect(shown(host('predict', 'review', true), predict)).toContain('the prediction');
	});

	it('mark Predict while the run waits there', () => {
		expect(shown(host('setup', 'review', true), predict)).toContain('waiting for you');
		expect(shown(host('setup', 'running', true), predict)).not.toContain('waiting for you');
	});

	it('keep Stop and Abort in the header wherever the Run card is not', () => {
		const ends = (step: string, inView: boolean) => {
			const body = shown(host(step, 'running', true), predict, inView);
			return [tag(body, 'act-stop') !== null, tag(body, 'act-abort') !== null];
		};
		for (const step of ['setup', 'predict']) expect(ends(step, true)).toEqual([true, true]);
		expect(ends('run', false)).toEqual([true, true]);
		expect(ends('run', true)).toEqual([false, false]);
	});
});

describe('a screen whose pages are whole views', () => {
	const page = { id: 'mp-1', name: 'Error Heatmap' };
	const host = { pageKinds: [{ id: 'grid', words: 'Matrix Grid' }], pages: [page], page, layout: { rate: 5 }, error: null, canAddPage: true, canRemovePage: false, renaming: null, dock: defaultDock(['run', 'drives']) };

	it('has the tabs with their menu, and nothing that places plots', () => {
		const body = render(PageTabs, { props: { screen: host } as never }).body;
		expect(body).toContain('Error Heatmap');
		expect(tag(body, 'page-add')).toContain('aria-haspopup="menu"');
		expect(tag(body, 'page-menu')).not.toBeNull();
		expect(tag(body, 'plot-add')).toBeNull();
		expect(tag(body, 'page-arrange')).toBeNull();
	});

	it('has the same dock, its cards under their names', () => {
		const body = render(Dock, { props: { screen: host, card: createRawSnippet(() => ({ render: () => '<p>card</p>' })) } as never }).body;
		expect(tag(body, 'dock-card-run')).not.toBeNull();
		expect(body).toMatch(/<h3[^>]*>Drives<\/h3>/);
	});
});

describe('a verb the Run card draws in its hold or end box', () => {
	const words = createRawSnippet(() => ({ render: () => '<p>view</p>' }));
	const page = { id: 'mp-1', name: 'Grid' };
	const screen = { pageKinds: [], pages: [page], page, layout: { rate: 5 }, error: null, canAddPage: true, canRemovePage: false, renaming: null, dock: defaultDock(['run']) };
	const shown = (state: string, verb: 'proceed' | 'reset', reason: string, review: string | null = null) => {
		const actions = new Proxy({}, { get: (_, k) => (k === verb ? off(reason) : gone) });
		const host = { run: { state, phase: '', end: state === 'finished' ? { outcome: 'operator_stop', at_s: 1, level_db: 0 } : null }, frame: null, actions, primary: verb, busy: null, isLive: state !== 'finished', isController: true, connected: true, levelHidden: false };
		return render(PulseRunView, { props: { host, screen, view: words, prefix: 't', review, cards: words, abortKeys: 'Esc' } as never }).body;
	};
	const times = (body: string, words_: string) => body.replace(/<[^>]*>/g, '\n').split(words_).length - 1;

	it('says once, there, why it cannot run', () => {
		const held = shown('review', 'proceed', 'Take control first.', 'Nothing drives until you proceed.');
		expect(times(held, 'Take control first.')).toBe(1);
		expect(tag(held, 'proceed-why')).not.toBeNull();
		// a test whose review words are the reason themselves
		expect(times(shown('review', 'proceed', 'A gate failed.', 'A gate failed.'), 'A gate failed.')).toBe(1);
		const ended = shown('finished', 'reset', 'The setup changed.');
		expect(times(ended, 'The setup changed.')).toBe(1);
		expect(tag(ended, 'reset-why')).not.toBeNull();
	});
});

describe('the level cards once the run has ended', () => {
	const text = (html: string) => html.replace(/<!--[\s\S]*?-->/g, '').replace(/<[^>]+>/g, '').replace(/\s+/g, ' ');
	const end = { outcome: 'completed', message: 'Done.', at_s: 60, level_db: 0, trip: null };

	it('count no time left at the level on Mixed Mode', () => {
		const status = (over: object) => ({ run_id: 'm-1', state: 'running', phase: 'full_level', mode: 'auto', level_db: 0, at_level_s: 59.5, remaining_at_level_s: 0.5, parts_s: 59.5, ...over });
		const card = (over: object) => text(render(MixedLevelCard, { props: { status: status(over), live: null, partName: () => '' } as never }).body);
		expect(card({})).toContain('59.5 s, 0.5 s left');
		expect(card({ state: 'finished', end })).toContain('59.5 s');
		expect(card({ state: 'finished', end })).not.toContain('left');
	});

	it('point no arrow the way of a sweep that will not run on Sine, and space the level from the one it goes to', () => {
		const status = (over: object) => ({ run_id: 's-1', state: 'running', phase: 'at_level', mode: 'auto', test: 'sweep', level_db: -6, frequency_hz: 500, direction: 'down', sweeps: { done: 1, of: 2 }, ...over });
		const card = (over: object, live: object | null = null) => render(SineLevelCard, { props: { status: status(over), live } as never }).body;
		expect(card({})).toContain('title="Sweeping down"');
		expect(card({ state: 'finished', sweeps: { done: 2, of: 2 }, end })).not.toContain('title="Sweeping');
		expect(text(card({}, { run_id: 's-1', level_db: -11.9, commanded_db: -6, channels: [] }))).toContain('-11.9 dB to -6.0 dB');
	});
});
