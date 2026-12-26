/**
 * (Rendered here, in the shell project, because the acquire folder's tests run in the runes
 * environment, which has no server render.) What every test type's screen shares: a verb that
 * cannot run stays drawn and off, and the Run Record section offers what the test keeps.
 */
import { createRawSnippet } from 'svelte';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import PulseScreen from '$lib/acquire/pulse/PulseScreen.svelte';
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
