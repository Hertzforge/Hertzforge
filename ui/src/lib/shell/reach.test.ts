/**
 * With a run live, a Stop and an Abort stand on the page whatever is folded, sized or shown beside
 * it. The page itself is measured by `tools/e2e-sim/reach_mock.mjs`, at every width and on every
 * test type; here are the rules it rests on.
 */
import { readFileSync } from 'node:fs';
import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import { EndsSeen } from '$lib/acquire/screen/endsSeen.svelte';
import RequestWaits from '$lib/agent/RequestWaits.svelte';
import { REQUEST } from '$lib/agent/fixtures/seatData';
import { panes, WORK_LEAST } from './pane/panes.svelte';
import TopBar from './TopBar.svelte';

const appOf = () => new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
const bar = (app: AppState) => render(TopBar, { props: { app } }).body;

/** The screen of Acquire a person is at; null while the service has not said whether a run is live. */
const at = (app: AppState, screen: AppState['tests']['screen']) => vi.spyOn(app.tests, 'screen', 'get').mockReturnValue(screen);

/** The window on a live Random run's own screen. */
function onRun(): AppState {
	const app = appOf();
	vi.spyOn(app.tests, 'live', 'get').mockReturnValue('random');
	vi.spyOn(app.acquire, 'isLive', 'get').mockReturnValue(true);
	const actions = app.acquire.actions;
	vi.spyOn(app.acquire, 'actions', 'get').mockReturnValue({ ...actions, stop: { visible: true, enabled: true, reason: null } });
	app.workspace = 'acquire';
	at(app, 'random');
	return app;
}

afterEach(() => {
	vi.restoreAllMocks();
	panes.set('agent', false);
});

describe('Stop and Abort of a live run', () => {
	it('stand on the top bar wherever the run screen does not show', () => {
		const app = onRun();
		expect(app.runOnScreen).toBe(true);
		expect(bar(app)).not.toContain('run-pill-abort');
		app.workspace = 'signals';
		expect(bar(app)).toContain('data-testid="run-pill-stop"');
		expect(bar(app)).toContain('data-testid="run-pill-abort"');
	});

	it('stand there too while the Run Log fills the window, and the pill brings the run back', () => {
		const app = onRun();
		app.runLog.shown = app.runLog.alone = true;
		expect([app.logFills, app.runOnScreen, app.atRun]).toEqual([true, false, true]);
		expect(bar(app)).toContain('data-testid="run-pill-stop"');
		expect(bar(app)).toContain('data-testid="run-pill-abort"');
		app.showRun();
		expect([app.logFills, app.runOnScreen]).toEqual([false, true]);
	});

	it('stand there for the test a series plays, away from the board', () => {
		const app = appOf();
		vi.spyOn(app.series, 'underWay', 'get').mockReturnValue(true);
		vi.spyOn(app.series, 'state', 'get').mockReturnValue('running');
		vi.spyOn(app.tests, 'live', 'get').mockReturnValue('series');
		vi.spyOn(app.mimo, 'isLive', 'get').mockReturnValue(true);
		app.workspace = 'acquire';
		at(app, 'series');
		expect(bar(app)).not.toContain('series-pill-abort');
		app.workspace = 'signals';
		expect(bar(app)).toContain('data-testid="series-pill-stop"');
		expect(bar(app)).toContain('data-testid="series-pill-abort"');
	});

	it('are in sight only while the page says that one of what draws them is', () => {
		const seen = new EndsSeen();
		const [card, line] = [{}, {}] as Element[];
		expect(seen.now, 'before a screen has drawn its own').toBe(true);
		seen.say(card, true);
		expect(seen.now).toBe(true);
		seen.say(card, false);
		expect(seen.now, 'scrolled past, or folded').toBe(false);
		seen.say(line, true);
		expect(seen.now).toBe(true);
		seen.say(line, null);
		expect(seen.now, 'the card alone, still out of sight').toBe(false);
	});

	it('have the least room of a package kept for them, in every pane that stands beside it', () => {
		const css = (file: string) => readFileSync(`src/lib/${file}`, 'utf8');
		expect(css('shell/Shell.svelte')).toMatch(/\n\t\.workspace \{[^}]*min-width: var\(--work-least\)/);
		// the agent's activity stands inside the workspace, beside the run screen
		expect(css('agent/ActivityPane.svelte')).toContain(`minmax(${WORK_LEAST}px, 1fr)`);
	});
});

describe('a request of an agent', () => {
	const asked = () => {
		const app = appOf();
		app.acquire.agent.requests = [REQUEST];
		return app;
	};

	it('waits in a pane on show, or a line of the frame says that it waits', () => {
		const app = asked();
		app.workspace = 'acquire';
		at(app, 'random');
		expect(app.requestsUnseen).toEqual([]);
		panes.set('agent', true);
		expect(app.requestsUnseen, 'the pane is folded').toEqual([REQUEST]);
		panes.set('agent', false);
		app.runLog.shown = app.runLog.alone = true;
		expect(app.requestsUnseen, 'the Run Log fills the window').toEqual([REQUEST]);
		app.runLog.alone = false;
		at(app, 'configure');
		expect(app.requestsUnseen, 'Configure has no such pane').toEqual([REQUEST]);
		at(app, 'random');
		app.workspace = 'signals';
		expect(app.requestsUnseen, 'another package').toEqual([REQUEST]);
	});

	it('is brought up from wherever it was not on show', () => {
		const app = asked();
		app.workspace = 'signals';
		app.runLog.shown = app.runLog.alone = true;
		panes.set('agent', true);
		app.showRequest();
		expect([app.workspace, app.tests.screen, app.requestsUnseen]).toEqual(['acquire', 'mimo_random', []]);
	});

	it('is named with who asks, and with the way to it', () => {
		const app = asked();
		app.workspace = 'signals';
		vi.spyOn(app.acquire, 'agentSeat', 'get').mockReturnValue({ enabled: true, ceiling: 2 } as never);
		const said = render(RequestWaits, { props: { app } }).body;
		expect(said).toContain('The agent Bench agent asks for approval.');
		expect(said).toContain('Show the Request');
		app.acquire.agent.requests = [];
		expect(render(RequestWaits, { props: { app } }).body).not.toContain('asks for approval');
	});
});
