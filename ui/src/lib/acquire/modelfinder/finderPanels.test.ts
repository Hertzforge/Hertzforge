// @vitest-environment node
/** The Model Finder's panels rendered over the goldens' states: each answer in words, and only what the service allows offered. */
import { readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import type { FinderCheck, FinderRun, FinderState } from '$lib/protocol/modelFinder';
import FinderEndCard from './FinderEndCard.svelte';
import FinderHere from './FinderHere.svelte';
import FinderHoldCard from './FinderHoldCard.svelte';
import FinderProtections from './FinderProtections.svelte';
import { releaseAction, settingAction, type FinderVerbContext } from './finderVerbs';

const DIR = `${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/golden/`;
const golden = (name: string) => JSON.parse(readFileSync(`${DIR}${name}.json`, 'utf-8'));
const HELD = golden('event_model_finder_status').data as FinderRun;
const DONE = golden('event_model_finder_finished').data as FinderRun;
const SIM_ONLY = golden('response_error_model_finder_simulator_only').error.message as string;
const ctx = (over: Partial<FinderVerbContext> = {}): FinderVerbContext => ({ connected: true, controller: true, run: null, setup: 'none', setupErrors: 0, pending: null, busy: null, runsHere: { allowed: true, reason: null, message: null }, ...over });
/** Text of the markup, without tags or runs of space. */
const words = (html: string) => html.replace(/<!--.*?-->/gs, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

/** A store reduced to what the panels read. */
function finder(now: FinderRun | null, over: Record<string, unknown> = {}) {
	const c = ctx({ run: now, setup: 'applied' });
	return { now, isLive: !!now && now.state !== 'finished', isController: true, setupStatus: 'applied', runsHere: { allowed: true, reason: null, message: null } as FinderCheck['runs_here'], setting: settingAction(c), holdAction: (a: never, r: string) => releaseAction(c, a, r), record: null, status: now as FinderState | null, ...over } as never;
}

describe('the panels', () => {
	it("say simulator only in the service's own words, and nothing where it may run", () => {
		const html = render(FinderHere, { props: { finder: finder(null, { runsHere: { allowed: false, reason: 'simulator_only', message: SIM_ONLY } }) } }).body;
		expect(words(html)).toContain('Simulator Only');
		expect(words(html)).toContain(SIM_ONLY);
		expect(render(FinderHere, { props: { finder: finder(null) } }).body).not.toContain('mf-simulator-only');
	});

	it('show a hold with what changed and only the words it lists', () => {
		const html = render(FinderHoldCard, { props: { finder: finder(HELD) } }).body;
		expect(words(html)).toContain(HELD.hold!.message);
		expect(words(html)).toContain('goes on with the climb');
		for (const r of HELD.hold!.reasons) expect(words(html)).toContain(r);
		expect(html).toContain('mf-release-continue');
		expect(html).toContain('mf-release-end_climb');
		const one = render(FinderHoldCard, { props: { finder: finder({ ...HELD, hold: { ...HELD.hold!, actions: ['end_climb'] } }) } }).body;
		expect(one).not.toContain('mf-release-continue');
		expect(render(FinderHoldCard, { props: { finder: finder(DONE) } }).body).not.toContain('mf-hold');
	});

	it('say a protection is off, in words, with who turned it off and why', () => {
		const changed = { by: 'A. Operator', reason: 'Known safe up to here.', at_unix: 1_700_000_000 };
		const now = { ...HELD, state: 'configured' as const, protections: { ...HELD.protections, widened_dips: { ...HELD.protections.widened_dips, on: false, changed } } };
		const html = render(FinderProtections, { props: { finder: finder(now), edit: true } }).body;
		expect(html).toMatch(/data-testid="mf-protection-widened_dips" data-on="false"/);
		expect(words(html)).toMatch(/Off Widened Dips Turn On/);
		expect(words(html)).toContain('Turned off by A. Operator');
		expect(words(html)).toContain('Known safe up to here.');
		// on the run screen it is shown and not offered
		expect(words(render(FinderProtections, { props: { finder: finder(now) } }).body)).not.toContain('Turn On');
	});

	it('end with the stored model, its whole hash and the way to its page, or why there is none', () => {
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const html = render(FinderEndCard, { props: { finder: finder(DONE), opener, modelOpener: opener } }).body;
		expect(words(html)).toContain(DONE.model!.content_hash);
		expect(html).toContain('mf-open-model');
		expect(words(html)).toContain(DONE.closing!.label);
		const none = render(FinderEndCard, { props: { finder: finder({ ...DONE, model: null, model_problem: 'An aborted run stores no model.' }), opener, modelOpener: opener } }).body;
		expect(none).not.toContain('mf-open-model');
		expect(words(none)).toContain('An aborted run stores no model.');
	});
});
