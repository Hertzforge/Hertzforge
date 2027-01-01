// With a run live, a Stop and an Abort are on the window and answer the pointer, whatever is open,
// folded, widened or drawn over the run. Every test type and a series, at four widths, in the
// installed Chrome on the shell's own mock services, so it needs no build and no Python.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/reach_mock.mjs [--shots <dir>] [--prefix <name>] [--widths <px,px>]
//                                     [--types <id,id>] [--picture <state>] [--headed]
//
// A run is not played: its state is put into the shell's store from the golden frame of its test
// (schema/golden), which draws the screen of a live run without waiting for one. Nothing here is a
// measurement, and nothing is sent to a service. Not part of `npm test`.
//
// The rule: at the middle of a Stop and of an Abort, what the pointer meets is that button. A
// button in the page that is covered, cut off or scrolled out of sight does not count, and neither
// does the Run Log's own Abort, which only writes a line in the log.

import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { freePort, screenshots, waitFor } from './harness.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(name);
	return i >= 0 ? args[i + 1] : undefined;
};
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-reach'));
const WIDTHS = (flag('--widths') ?? '1100,1280,1440,1728').split(',').map(Number);
const HEIGHT = 800;
fs.mkdirSync(SHOTS, { recursive: true });
const { shot, shots } = screenshots(SHOTS, flag('--prefix') ?? 'reach');

const golden = (file) => JSON.parse(fs.readFileSync(path.join(ROOT, 'schema', 'golden', file), 'utf8')).data;
/** Each test type: its store and its pages in the shell's state, and the frame its run's state is read from. */
const TYPES = {
	random: ['acquire', 'display', 'event_random_state.json'],
	sine: ['sine', 'sineViews', 'event_sine_state.json'],
	mixed: ['mixed', 'mixedViews', 'event_mixed_state.json'],
	shock: ['shock', 'shockViews', 'event_shock_state.json'],
	srs: ['srs', 'srsViews', 'event_srs_state.json'],
	twr: ['twr', 'twrViews', 'event_twr_state.json'],
	recorder: ['recorder', 'recorderViews', 'event_recorder_state.json'],
	explorer: ['explorer', 'explorerViews', 'event_explorer_state.json'],
	playback: ['playback', 'playbackViews', 'event_playback_state.json'],
	modal_test: ['modalTest', null, 'event_modal_test_state.json'],
	model_finder: ['modelFinder', null, 'event_model_finder_status.json'],
	mimo_random: ['mimo', 'mimoViews', 'event_mimo_random_status.json'],
	mimo_shock: ['mimoShock', 'mimoShockViews', 'event_mimo_shock_state.json'],
	mimo_sine: ['mimoSine', 'mimoSineViews', 'event_mimo_sine_state.json'],
	mimo_mixed: ['mimoMixed', 'mimoMixedViews', 'event_mimo_mixed_state.json'],
	mimo_twr: ['mimoTwr', 'mimoTwrViews', 'event_mimo_twr_state.json'],
	series: ['series', null, 'series/event_changed.json']
};
/** The state a live run of each stands in; the golden may show another. */
const LIVE = { modal_test: 'measuring', model_finder: 'held' };
const chosen = (flag('--types') ?? Object.keys(TYPES).join(',')).split(',');

const children = [];
process.on('exit', () => {
	for (const c of children) if (c.exitCode === null) c.kill('SIGTERM');
});
process.on('SIGINT', () => process.exit(130));

const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok, detail });
	if (!ok) console.log(`FAIL  ${name}${detail ? `  (${detail})` : ''}`);
	return ok;
}

const shellPort = await freePort();
children.push(spawn(process.execPath, [path.join(ROOT, 'ui', 'node_modules', 'vite', 'bin', 'vite.js'), 'dev', '--host', '127.0.0.1', '--port', String(shellPort), '--strictPort'], { cwd: path.join(ROOT, 'ui'), stdio: 'ignore' }));
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !args.includes('--headed') });

/** What stands for Stop and for Abort, and which of them the pointer meets. */
const reached = (page) => page.evaluate(() => {
	const met = (ids) => ids.flatMap((id) => [...document.querySelectorAll(`[data-testid="${id}"]`)]).filter((b) => {
		const r = b.getBoundingClientRect();
		if (!r.width || !r.height) return false;
		const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2);
		return at !== null && b.contains(at);
	}).map((b) => b.dataset.testid);
	return { stop: met(['act-stop', 'run-pill-stop', 'series-stop-act', 'series-pill-stop']), abort: met(['act-abort', 'run-pill-abort', 'series-abort', 'series-pill-abort']) };
});

/**
 * What can be open, folded or drawn over a run: each is done in the page, with the shell's state
 * `app`, its `panes`, the test's pages `screen` and the test's id. A state that a test does not
 * have (a dock, a page of plots) is left out with `needs`.
 */
const STATES = [
	['as it opens', () => {}],
	['project open', ({ keep }) => keep({ project: { size: 280 } }, ['project'])],
	['project at its widest', ({ keep }) => keep({ project: { size: 640 } }, ['project'])],
	['project and log at their defaults', ({ app, keep }) => (keep({}, ['project']), (app.runLog.shown = true))],
	['project 616 and log 490', ({ app, keep }) => (keep({ project: { size: 616 }, runlog: { size: 490 } }, ['project']), (app.runLog.shown = true))],
	['project and log at their widest', ({ app, keep }) => (keep({ project: { size: 640 }, runlog: { size: 1400 } }, ['project']), (app.runLog.shown = true))],
	['the same with the menu folded', ({ app, keep }) => (keep({ project: { size: 640 }, runlog: { size: 1400 }, menu: { folded: true } }, ['project']), (app.runLog.shown = true))],
	['agent activity at its widest', ({ app, keep, agent }) => (keep({ agent: { size: 640 } }, ['project']), agent())],
	['agent activity, project and log at their widest', ({ app, keep, agent }) => (keep({ agent: { size: 640 }, project: { size: 640 }, runlog: { size: 1400 } }, ['project']), agent(), (app.runLog.shown = true))],
	['console at its highest', ({ keep }) => keep({ console: { size: 600, folded: false } })],
	['the log fills the window', ({ app }) => ((app.runLog.shown = true), (app.runLog.alone = true))],
	['another package', ({ app }) => app.go('report')],
	['another package with everything open', ({ app, keep }) => (keep({ project: { size: 640 }, runlog: { size: 1400 } }, ['project']), (app.runLog.shown = true), app.go('report'))],
	['Configure', ({ app }) => app.tests.toConfigure()],
	['the Setup step', ({ store }) => ('step' in store ? (store.step = 'setup') : 'tab' in store && (store.tab = 'station'))],
	['controls folded', ({ screen }) => screen.setDockSide('collapsed'), 'dock'],
	['controls at their widest', ({ screen }) => screen.setDockSize(640), 'dock'],
	['controls at their widest, project and log too', ({ app, screen, keep }) => (screen.setDockSize(640), keep({ project: { size: 640 }, runlog: { size: 1400 } }, ['project']), (app.runLog.shown = true)), 'dock'],
	['controls at the bottom', ({ screen }) => screen.setDockSide('bottom'), 'dock'],
	['controls at the bottom at their highest, and the console', ({ screen, keep }) => (screen.setDockSide('bottom'), screen.setDockSize(520), keep({ console: { size: 600, folded: false } })), 'dock'],
	['the Run card folded to its title', ({ screen }) => screen.setCardOpen('run', false), 'dock'],
	['the Run card last', ({ screen }) => screen.moveCard('run', 99), 'dock'],
	['a plot fills the page', ({ screen }) => screen.toggleMaximize(screen.page.panels[0].id), 'panels'],
	['the Controls menu open', ({ press }) => press('dock-menu'), 'dock'],
	['the Run card menu open', ({ press }) => press('dock-card-menu-run'), 'dock'],
	['the Hand Off panel open', ({ agent, handOff }) => (agent(), handOff())],
	['the Hand Off panel open, controls at the bottom', ({ screen, agent, handOff }) => (screen.setDockSide('bottom'), agent(), handOff()), 'dock'],
	['the Hand Off panel open, then the project and the log', ({ app, keep, agent, handOff }) => (agent(), handOff(), setTimeout(() => (keep({}, ['project']), (app.runLog.shown = true)), 60))],
	['the Controls menu open, project and log too', ({ app, keep, press }) => (keep({}, ['project']), (app.runLog.shown = true), press('dock-menu')), 'dock']
].map(([name, act, needs = '']) => ({ name, act: act.toString(), needs }));

/**
 * The narrowest a package can be with its Stop and Abort in reach, over how its controls can stand,
 * and with the longest line its header has: nobody in control, and the run about to stop. What the
 * shell keeps for a package must be no less.
 */
async function leastOf(id) {
	const kept = await page.evaluate(async () => (await import('/src/lib/shell/pane/panes.svelte.ts')).WORK_LEAST);
	let least = 0;
	for (const name of ['as it opens', 'controls folded', 'controls at their widest', 'controls at the bottom', 'the Run card folded to its title']) {
		const { act, needs } = STATES.find((s) => s.name === name);
		if (!(await page.evaluate((needs) => globalThis.__reach.has[needs], needs))) continue;
		await page.evaluate((body) => globalThis.__reach.act(body), act);
		await page.evaluate(() => globalThis.__reach.orphan());
		let width = kept;
		for (; width >= 200; width -= 20) {
			await page.evaluate((w) => Object.assign(document.querySelector('.workspace').style, { flex: 'none', minWidth: '0', width: `${w}px` }), width);
			await page.waitForTimeout(60);
			const found = await reached(page);
			if (!found.stop.length || !found.abort.length) break;
		}
		least = Math.max(least, width + 20);
	}
	check(`${id}: Stop and Abort stand in the room the shell keeps for a package`, least <= kept, `${least} px of ${kept}`);
	console.log(`      ${id}: Stop and Abort are in reach down to ${least} px`);
}

/** The panes sized by hand beside a run, and the window made narrower with them as they are: at every step the rule holds, and wide again they are as they were. */
async function sizedLive(id, width) {
	const at = `${id} ${width}: sized by hand`;
	const holds = async (name) => {
		await page.waitForTimeout(60);
		const found = await reached(page);
		check(`${at}, ${name}`, found.stop.length > 0 && found.abort.length > 0, `Stop by ${found.stop.join(', ') || 'none'}; Abort by ${found.abort.join(', ') || 'none'}`);
	};
	const wide = (pane) => page.locator(`[data-pane="${pane}"]`).evaluate((e) => Math.round(e.getBoundingClientRect().width));
	const { act } = STATES.find((s) => s.name === 'project and log at their defaults');
	await page.evaluate((body) => globalThis.__reach.act(body), act);
	await page.waitForTimeout(120);
	for (const [pane, way, key] of [['project', 1, 'Shift+ArrowRight'], ['runlog', -1, 'Shift+ArrowLeft']]) {
		const edge = page.locator(`[data-testid="pane-edge-${pane}"]`);
		if (!(await edge.isVisible())) continue; // folded for want of room
		const from = await edge.boundingBox();
		await page.mouse.move(from.x + from.width / 2, 400);
		await page.mouse.down();
		for (const by of [40, 120, 300, 700]) {
			await page.mouse.move(from.x + way * by, 400, { steps: 3 });
			await holds(`the edge of ${pane} dragged ${by} px`);
		}
		await page.mouse.up();
		await edge.focus();
		for (let i = 0; i < 6; i++) await page.keyboard.press(key);
		await holds(`the edge of ${pane} moved by the arrow keys`);
	}
	const before = [await wide('project'), await wide('runlog')];
	for (let to = width; to >= 1100; to -= 90) {
		await page.setViewportSize({ width: to, height: HEIGHT });
		await holds(`the window then ${to} px`);
	}
	await page.setViewportSize({ width, height: HEIGHT });
	await page.waitForTimeout(120);
	const after = [await wide('project'), await wide('runlog')];
	check(`${at}, and wide again as they were`, before.every((w, i) => Math.abs(w - after[i]) <= 1), `${before} px, then ${after} px`);
}

let page = null;
let failed = null;
const wrong = [];
try {
	await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok);
	for (const width of WIDTHS) {
		for (const id of chosen) {
			const ctx = await browser.newContext({ viewport: { width, height: HEIGHT } });
			page = await ctx.newPage();
			page.setDefaultTimeout(10_000);
			page.on('pageerror', (e) => wrong.push(`${id}: ${e}`));
			await page.goto(`http://127.0.0.1:${shellPort}/?mock=1&theme=dark#acquire`); // an address with a package: no landing page first
			await page.locator('[data-testid="station-unnamed"]').first().click({ timeout: 60_000 }); // the dev server's first build
			const [store, screen, file] = TYPES[id];
			const status = { ...golden(file), state: LIVE[id] ?? 'running', end: null };
			await page.evaluate(async ({ id, store, screen, status, series }) => {
				const { getApp } = await import('/src/lib/app/state.svelte.ts');
				const { panes, PANES_KEY } = await import('/src/lib/shell/pane/panes.svelte.ts');
				const app = getApp();
				await app.acquire.claim();
				app.go('acquire');
				app.tests.view = id;
				const held = app[store];
				if (id === 'series') app.mimo.status = series;
				held[store === 'acquire' ? 'run' : 'status'] = status;
				if ('step' in held && id !== 'series') held.step = 'run';
				if (store === 'acquire') held.tab = 'live';
				const views = screen ? app[screen] : null;
				const first = views ? JSON.stringify(views.dock) : '';
				/** The agent's seat, as the session gives it to the store and to the activity beside a run. */
				const seat = (now) => (app.acquire.agentSeat = app.acquire.agent.seat = now);
				globalThis.__reach = {
					orphan: () => {
						app.acquire.orphanDeadline = Date.now() + 25_000;
						return new Promise((done) => requestAnimationFrame(done));
					},
					has: { '': true, dock: views !== null && 'setDockSide' in views, panels: views !== null && 'toggleMaximize' in views && (views.page.panels?.length ?? 0) > 0 },
					act: (body) => {
						// every state starts from the window as it opens
						localStorage.removeItem(PANES_KEY);
						Object.assign(app.runLog, { shown: false, alone: false });
						seat({ enabled: false, ceiling: 0 });
						app.go('acquire');
						app.tests.view = id;
						if ('step' in held && id !== 'series') held.step = 'run';
						if (store === 'acquire') held.tab = 'live';
						if (views) {
							if ('maximized' in views) views.maximized = null;
							Object.assign(views.dock, JSON.parse(first));
						}
						for (const pop of document.querySelectorAll('.pop, [data-agent="hand-off"]')) pop.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
						panes.kept = {};
						panes.set('project', true);
						return new Promise((done) => requestAnimationFrame(() => {
							const keep = (record, open = []) => {
								localStorage.setItem(PANES_KEY, JSON.stringify(record));
								panes.reread();
								for (const pane of open) panes.set(pane, false);
							};
							const press = (testid) => document.querySelector(`[data-testid="${testid}"]`).click();
							// the button comes with the seat, a frame after it
							const handOff = () => setTimeout(() => document.querySelector('[data-agent="hand-off-open"]')?.click(), 30);
							new Function(`return ${body}`)()({ app, handOff, panes, screen: views, store: held, keep, press, agent: () => seat({ enabled: true, ceiling: 3 }) });
							done();
						}));
					}
				};
			}, { id, store, screen, status, series: { ...golden(TYPES.mimo_random[2]), state: 'running', end: null } });
			await page.waitForTimeout(400);
			for (const { name, act, needs } of STATES) {
				if (!(await page.evaluate((needs) => globalThis.__reach.has[needs], needs))) continue;
				await page.evaluate((body) => globalThis.__reach.act(body), act);
				await page.waitForTimeout(name.includes('Hand Off') ? 500 : 120);
				// a state that did not come about proves nothing
				if (name.startsWith('agent activity')) check(`${id} ${width}: ${name}, and it is there`, (await page.locator('[data-pane="agent"]').count()) === 1);
				if (name.includes('Hand Off') && (await page.locator('[data-agent="hand-off-open"]').count())) {
					const box = page.locator('[data-agent="hand-off"]');
					check(`${id} ${width}: ${name}, and it is there, whole on the window`, (await box.count()) === 1 && (await box.evaluate((e) => ((r) => r.top >= 0 && r.left >= 0 && r.bottom <= innerHeight && r.right <= innerWidth && r.height > 200)(e.getBoundingClientRect()))));
				}
				const found = await reached(page);
				const ok = check(`${id} ${width}: ${name}`, found.stop.length > 0 && found.abort.length > 0, `Stop by ${found.stop.join(', ') || 'none'}; Abort by ${found.abort.join(', ') || 'none'}`);
				if ((!ok && shots.length < 40) || name === flag('--picture')) await shot(page, `${id}_${width}_${name.replace(/\W+/g, '_')}`);
			}
			if (width === WIDTHS.at(-1)) await sizedLive(id, width);
			if (width === WIDTHS[0]) await leastOf(id);
			await ctx.close();
			console.log(`      ${id} ${width}: ${results.filter((r) => r.ok && r.name.startsWith(`${id} ${width}:`)).length} of ${results.filter((r) => r.name.startsWith(`${id} ${width}:`)).length}`);
		}
	}
	check('nothing went wrong in the page', wrong.length === 0, wrong.slice(0, 5).join('; '));
} catch (e) {
	failed = e;
	check('the script ran to its end', false, String(e).split('\n')[0]);
	console.error(e);
	if (page) await shot(page, 'failed').catch(() => {});
} finally {
	await browser.close();
}
const good = results.filter((r) => r.ok).length;
console.log(`\n${good} of ${results.length} checks passed${failed ? '; stopped before its end' : ''}. ${shots.length} screenshots in ${SHOTS}`);
process.exit(good === results.length && !failed ? 0 : 1);
