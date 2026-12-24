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
import FinderNarrowDips from './FinderNarrowDips.svelte';
import FinderPlaying from './FinderPlaying.svelte';
import FinderProtections from './FinderProtections.svelte';
import FinderRunPanel from './FinderRun.svelte';
import { finderActions, narrowDipsAction, releaseAction, settingAction, type FinderVerbContext } from './finderVerbs';

const DIR = `${dirname(fileURLToPath(import.meta.url))}/../../../../../schema/golden/`;
const golden = (name: string) => JSON.parse(readFileSync(`${DIR}${name}.json`, 'utf-8'));
const HELD = golden('event_model_finder_status').data as FinderRun;
const DONE = golden('event_model_finder_finished').data as FinderRun;
const PLAYING = golden('event_model_finder_playing').data as FinderRun;
const NEXT = golden('event_model_finder_next').data as FinderRun;
const FAILED = golden('event_model_finder_failed').data as FinderRun;
const SIM_ONLY = golden('response_error_model_finder_simulator_only').error.message as string;
const ctx = (over: Partial<FinderVerbContext> = {}): FinderVerbContext => ({ connected: true, controller: true, run: null, setup: 'none', setupErrors: 0, pending: null, busy: null, runsHere: { allowed: true, reason: null, message: null }, ...over });
/** Text of the markup, without tags or runs of space. */
const words = (html: string) => html.replace(/<!--.*?-->/gs, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');

/** A store reduced to what the panels read. */
function finder(now: FinderRun | null, over: Record<string, unknown> = {}) {
	const c = ctx({ run: now, setup: 'applied' });
	return { now, isLive: !!now && now.state !== 'finished', isController: true, setupStatus: 'applied', runsHere: { allowed: true, reason: null, message: null } as FinderCheck['runs_here'], setting: settingAction(c), narrowDips: (on: boolean) => narrowDipsAction(c, on), gauges: now?.plan.gauges ?? [], gauge: now?.plan.gauges[0] ?? null, shown: { gauge: null, drive: null, burst: null }, live: null, holdAction: (a: never, r: string) => releaseAction(c, a, r), record: null, status: now as FinderState | null, ...over } as never;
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

	it('show the burst playing with its stage, its running response, how near its limit it is and its prediction', () => {
		const live = golden('response_model_finder_live').result;
		const name = (c: number) => `Channel ${c}`;
		const html = render(FinderPlaying, { props: { finder: finder(PLAYING, { live }), name } }).body;
		expect(html).toMatch(/data-testid="mf-now"[^>]* data-what="burst" data-frames="5"/);
		expect(html).toContain('mf-live-plot');
		expect(words(html)).toContain('Burst 2. Playing -4.5 dB, half step: stage 3 of 4, frame 5 of 8.');
		expect(words(html)).toContain('Nearest to a limit now: Channel 1, 7.5 dB under at 143 Hz.');
		expect(words(html)).toContain('Nearest to a cut in this burst: Channel 1,');
		expect(words(html)).toContain('21.9%');
		const next = render(FinderPlaying, { props: { finder: finder(NEXT), name } }).body;
		expect(words(next)).toContain('About to play -4.5 dB, half step.');
		expect(next).toContain('mf-predicted');
		// a run that plays nothing has no such panel, and a spectrum of another run is not drawn
		expect(render(FinderPlaying, { props: { finder: finder(HELD, { live }), name } }).body).not.toContain('mf-now');
		expect(render(FinderPlaying, { props: { finder: finder(PLAYING, { live: { ...live, run_id: 'other' } }), name } }).body).not.toContain('mf-live-plot');
	});

	it('hold a step that could not be judged and a burst far over with only what the service allows', () => {
		const hold = (what: 'not_judged' | 'far_over', reasons: string[]) => render(FinderHoldCard, { props: { finder: finder({ ...HELD, hold: { ...HELD.hold!, what, reasons } }) } }).body;
		const unsure = words(hold('not_judged', ['the averages at gauge 1 scatter by 2.1 dB']));
		expect(unsure).toContain('Held: The Last Step Could Not Be Judged');
		expect(unsure).toContain('the averages at gauge 1 scatter by 2.1 dB');
		expect(unsure).toContain('goes on to the next level without a verdict');
		expect(words(hold('far_over', []))).toContain('No higher level is played');
	});

	it('offer the last burst with narrow dips off, with what it costs beside the switch', () => {
		const ready = { ...HELD, state: 'configured' as const, hold: null };
		const html = render(FinderNarrowDips, { props: { finder: finder(ready) } }).body;
		expect(html).toContain('data-on="false"');
		expect(words(html)).toContain('The drive may rise by 12 dB');
		expect(words(html)).toContain('One more burst at the ceiling');
		expect(words(html)).toContain('Turn On');
	});

	it('promise nothing more of a run that is over, and give the time driven as one number', () => {
		const opener = { opening: false, error: null, open: () => {} } as never;
		const page = (now: FinderRun) => render(FinderRunPanel, { props: { finder: finder(now, { actions: finderActions(ctx({ run: now, setup: 'applied' })), primary: null, run: { state: now.state }, chip: { state: now.state, label: now.state, detail: '' }, burst: null, log: [], logs: [] }), abortKeys: 'Esc', opener, modelOpener: opener } }).body;
		const failed = words(page({ ...FAILED, surveys: [], bursts: [], closing: null }));
		expect(failed).toContain('Not measured');
		expect(failed).toContain('The run ended before a burst was measured.');
		expect(failed).not.toMatch(/Not yet|once the first survey ends|has ended yet|once a burst ends/);
		const live = page({ ...PLAYING, clock: { ...PLAYING.clock, driven_s: 27.8 }, exposure: { ...PLAYING.exposure, driven_s: 22.8 } });
		expect(words(live)).toContain('Not yet');
		expect(words(live)).not.toContain('22.8 s');
	});

	it('end a run whose survey could not be used by name, with what to do and whose article it was', () => {
		const opener = { at: () => 'idle', open: () => {}, refusal: null, busy: false } as never;
		const html = render(FinderEndCard, { props: { finder: finder(FAILED), opener, modelOpener: opener } }).body;
		expect(html).toContain('data-reason="poor_coherence"');
		expect(words(html)).toContain('Failed: The Gauges Did Not Follow the Drives');
		expect(words(html)).toMatch(/What to do next\. Check that every drive/);
		expect(words(html)).toContain('Bracket, part B-1, revision B');
		expect(words(html)).toContain('Serial 0007');
	});
});
