import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { runActions, type RunContext } from './actions';
import { NO_MODEL, StoredModel, type ModelHost } from './model/storedModel.svelte';
import { appliesFirst, flowNoteOf, opensNew, proceedHold, runHold, standing, startHold, type FlowHost } from './setupFlow';

/** The screens with a setup footer of their own; every other test's is on the pulse screen's. */
const SCREENS = ['RandomScreen.svelte', 'pulse/PulseScreen.svelte'];

const TABS = [
	{ label: 'Channels', errors: 0, warnings: 0 },
	{ label: 'Targets', errors: 0, warnings: 0 }
];
const wrong = (n: number) => TABS.map((t, i) => (i ? t : { ...t, errors: n }));
const FREE = { seedAwaited: null, restored: null };

function host(over: Partial<RunContext> = {}, state = 'unconfigured'): FlowHost {
	const run = { state, phase: 'idle' } as RunContext['run'];
	const ctx: RunContext = { connected: true, role: 'controller', run, setup: 'none', setupErrors: 0, busy: null, pending: null, ...over };
	return { isLive: false, isController: ctx.role === 'controller', busy: ctx.busy, run, setupStatus: ctx.setup, actions: runActions(ctx), primary: null };
}

describe('the one state between a setup and its run', () => {
	it('counts what stands before a run for the strip of a folded summary', () => {
		expect([standing(TABS, 0, null), standing(wrong(3), 0, null), standing(wrong(3), 0, 'Load the stored model.')]).toEqual([0, 3, 4]);
		// what the start needs says the missing model itself
		expect(standing(TABS, 2, 'Load the stored model.')).toBe(2);
	});

	it('never says nothing is missing beside a section with errors', () => {
		const h = host();
		const hold = proceedHold(h, wrong(8), FREE);
		expect(hold).toBe('Fix the 8 errors on Channels first.');
		expect(flowNoteOf(h, wrong(8), FREE, hold)).toEqual({ tone: 'warn', text: hold });
		expect(proceedHold(h, wrong(1), FREE)).toBe('Fix the error on Channels first.');
	});

	it('holds Proceed to Run on what is to fix, whatever the service holds, and leaves Run in the header to a run already held', () => {
		for (const setup of ['none', 'changed', 'unread'] as const) {
			const h = host({ setup, setupErrors: 4 }, setup === 'none' ? 'unconfigured' : 'configured');
			const hold = proceedHold(h, wrong(4), FREE);
			expect(hold, setup).toBe('Fix the 4 errors on Channels first.');
			expect(flowNoteOf(h, wrong(4), FREE, hold), setup).toEqual({ tone: 'warn', text: hold });
			expect(runHold(h, wrong(4), FREE), setup).toBe(setup === 'unread' ? null : hold);
		}
	});

	it('sends the setup on the screen with Proceed to Run where the service holds one this screen has not read, and leaves that one to Run in the header', () => {
		const unread = host({ setup: 'unread' }, 'configured');
		expect(appliesFirst(unread, true)).toBe(true);
		expect(appliesFirst(unread, false)).toBe(false);
		expect(appliesFirst(host({ setup: 'changed' }, 'configured'), false)).toBe(true);
		expect(appliesFirst(host({ setup: 'applied' }, 'configured'), true)).toBe(false);
		expect(appliesFirst({ ...unread, isLive: true }, true)).toBe(false);
		expect(appliesFirst(host({ setup: 'unread', role: 'observer' }, 'configured'), true)).toBe(false);
		expect(flowNoteOf(unread, TABS, FREE, null)).toEqual({ tone: 'warn', text: 'The service holds a setup this screen has not read back. Proceed to Run applies this one in its place; Run, above, shows the one it holds.' });
		for (const screen of SCREENS)
			expect(readFileSync(resolve(process.cwd(), 'src/lib/acquire', screen), 'utf8'), screen).toMatch(/if \(appliesFirst\(\w+, fresh\)\)/);
	});

	it('holds Proceed to Run while a seed is awaited, applied setup or not, and never an observer', () => {
		const waits = { seedAwaited: 'The seed of "Floor Spec" is being read. Take it, or cancel it, before a run.', restored: null };
		for (const setup of ['none', 'applied', 'unread', 'changed'] as const) expect(proceedHold(host({ setup }), TABS, waits)).toBe(waits.seedAwaited);
		expect(proceedHold(host({ role: 'observer' }), TABS, waits)).toBeNull();
	});

	it('says why Start waits beside a setup the service holds', () => {
		const held = host({ setup: 'applied', tableRestored: true }, 'configured');
		expect(startHold(held)).toMatch(/channel table/);
		const note = flowNoteOf(held, TABS, { seedAwaited: null, restored: {} }, null);
		expect(note.tone).toBe('warn');
		expect(note.text).toMatch(/^The service holds this setup\. Start waits: Review and apply the channel table first/);
		const free = host({ setup: 'applied' }, 'configured');
		expect(startHold(free)).toBeNull();
		expect(flowNoteOf(free, TABS, FREE, null)).toEqual({ tone: 'pass', text: 'The service holds this setup.' });
	});

	it('says the channel table is not applied before the setup is sent, not that nothing is missing', () => {
		expect(flowNoteOf(host(), TABS, { seedAwaited: null, restored: {} }, null).text).toMatch(/Start waits: Review and apply the channel table first/);
		expect(flowNoteOf(host(), TABS, FREE, null).text).toBe('Nothing is missing. Proceed to Run applies the setup.');
	});

	it('says nothing is missing only of the setup the service has read, as it stands', () => {
		const of = (over: Partial<FlowHost>) => flowNoteOf({ ...host(), ...over }, TABS, FREE, null).text;
		expect(of({ checking: true, key: 'b', checkedKey: 'a' })).toBe('The control service is checking this setup. Proceed to Run applies it.');
		expect(of({ checking: false, key: 'b', checkedKey: 'a' })).toMatch(/has not checked this setup yet/);
		expect(of({ checking: false, key: 'b', checkedKey: 'b' })).toBe('Nothing is missing. Proceed to Run applies the setup.');
	});

	it('says what the station lacks beside a setup that is ready', () => {
		const of = (startNeeds: string[]) => flowNoteOf({ ...host(), startNeeds }, TABS, FREE, null);
		expect(of(['Choose the structure.'])).toEqual({ tone: 'warn', text: 'Proceed to Run applies the setup. Start waits: Choose the structure.' });
		expect(of(['Choose the structure.', 'Set the rate.'])).toEqual({ tone: 'warn', text: 'Proceed to Run applies the setup. Start waits for 2 things: 1. Choose the structure. 2. Set the rate.' });
	});

	it('names every thing that holds Start once the service has the setup too: the Summary that lists them can be folded', () => {
		const reason = '2 things hold Start, each listed with what to do.';
		const start = { visible: true, enabled: false, reason };
		const held = { ...host({ setup: 'applied' }, 'configured'), startNeeds: ['Choose the structure.', 'Set the rate.'] };
		expect(flowNoteOf({ ...held, actions: { ...held.actions, start } }, TABS, FREE, null).text).toBe('The service holds this setup. Start waits for 2 things: 1. Choose the structure. 2. Set the rate.');
		// beside errors in the sections too, which come first
		const wrong = [{ label: 'Channels', errors: 1, warnings: 0 }];
		const first = 'Fix the error on Channels first.';
		expect(flowNoteOf({ ...host(), startNeeds: held.startNeeds }, wrong, FREE, first).text).toBe(`${first} Start waits for 2 things: 1. Choose the structure. 2. Set the rate.`);
		expect(flowNoteOf(held, wrong, FREE, null).text).toBe(`The service holds this setup. ${first} Start waits for 2 things: 1. Choose the structure. 2. Set the rate.`);
		expect(flowNoteOf({ ...host(), startNeeds: held.startNeeds }, wrong, FREE, 'Take the seed first.').text, 'another hold is said by itself').toBe('Take the seed first.');
	});

	it('says Start waits for a stored model not loaded, and why, in the words the model has for it', () => {
		const stored = new StoredModel({ acq: { control: { on: () => () => {} } }, storage: null, draftKey: '', prefix: 'random', status: { state: 'configured' }, places: { source: 'on the Schedule tab' } } as unknown as ModelHost);
		expect(stored.missing).toBeNull();
		stored.draft.source = 'model';
		const why = 'load the stored model, on the Schedule tab.';
		expect(stored.missing).toBe(why);
		const applied = host({ setup: 'applied', model: { ...NO_MODEL, startWhy: stored.startWhy } }, 'configured');
		expect(flowNoteOf(applied, TABS, FREE, null, undefined, why)).toEqual({ tone: 'warn', text: 'The service holds this setup. Start waits: Load the stored model first, on the Schedule tab.' });
		// before the setup is applied, and where Start itself says nothing yet
		for (const h of [host(), host({ setup: 'applied' }, 'configured')]) expect(flowNoteOf(h, TABS, FREE, null, undefined, why)).toEqual({ tone: 'warn', text: `1 thing before a run: ${why}` });
	});

	it('is unchanged by a setup that lacks no model, and says what comes first before one that does', () => {
		const states = [host(), host({ setup: 'applied' }, 'configured'), host({ setup: 'applied' }, 'finished'), host({ setup: 'unread' }, 'configured'), host({ role: 'observer' })];
		for (const h of states) expect(flowNoteOf(h, TABS, FREE, null, undefined, null)).toEqual(flowNoteOf(h, TABS, FREE, null));
		const why = 'load the stored model, on the Schedule section.';
		expect(flowNoteOf({ ...host(), isLive: true }, TABS, FREE, null, undefined, why).tone).toBe('info');
		expect(flowNoteOf(host({ role: 'observer' }), TABS, FREE, null, undefined, why).text).toMatch(/^Observing/);
		const h = host();
		const hold = proceedHold(h, wrong(2), FREE);
		expect(flowNoteOf(h, wrong(2), FREE, hold, undefined, why).text).toBe('Fix the 2 errors on Channels first.');
	});

	it('opens a new run after one that ended with the same setup, and only then', () => {
		const ended = host({ setup: 'applied' }, 'finished');
		expect(opensNew(ended)).toBe(true);
		expect(flowNoteOf(ended, TABS, FREE, null).text).toMatch(/Proceed to Run opens a new run/);
		expect(opensNew(host({ setup: 'changed' }, 'finished')), 'a changed setup is applied, which makes the new run').toBe(false);
		expect(opensNew(host({ setup: 'applied' }, 'configured'))).toBe(false);
		expect(opensNew(host({ setup: 'applied', role: 'observer' }, 'finished'))).toBe(false);
		for (const screen of SCREENS) {
			const text = readFileSync(fileURLToPath(new URL(screen, import.meta.url)), 'utf8');
			expect(text, screen).toMatch(/fresh && opensNew\(/);
			expect(text, screen).toMatch(/data-testid="proceed-to-run"[^\n]*onclick=\{\(\) => proceed\(true\)\}/);
			expect(text, `${screen}: Run in the header still shows the last run`).toMatch(/proceed\(\)/);
		}
	});

	it('is what every screen with a setup footer reads', () => {
		expect(readFileSync(resolve(process.cwd(), 'src/lib/acquire/mimo/MimoRandomScreen.svelte'), 'utf8')).toContain('<PulseScreen');
		for (const screen of SCREENS) {
			const text = readFileSync(fileURLToPath(new URL(screen, import.meta.url)), 'utf8');
			expect(text, screen).toContain('proceedHold(');
			expect(text, screen).toContain('flowNoteOf(');
		}
	});
});
