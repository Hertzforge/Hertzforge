// The panes of the shell, driven through the installed Chrome: every pane of every package folded,
// opened, sized and kept across a reload, at three widths, light and dark. The test screens and
// Simulate run on the shell's own mock control service, so it needs no build. Analysis, Specify and
// Report need a project, which only the real analysis service opens; it is started on a free port.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/panes_mock.mjs [--python <python with hertzforge>] [--shots <dir>]
//                                     [--prefix <name>] [--widths <px,px>] [--headed]
//
// `--widths 0` leaves the sweep of 1 and 2 out.
//
// The numbers on the mock's plots are made up; nothing here is a measurement. Not part of `npm test`.
//
// 1. For each of 1,280, 1,440 and 1,728 pixels, light and dark, and in each package:
//    - the project pane is the leftmost and the package menu is beside it;
//    - each pane folds to a strip with its name and opens again, the focus on the button that undoes it;
//    - its edge answers the arrow keys, Shift, a drag and a double-click;
//    - what is folded and sized is the same after a reload;
//    - with every pane open nothing runs past the side of the window.
// 2. A test's setup shows its whole channel table, or says that the table scrolls.
// 3. A run: the project pane folds itself, opened it stays open, and leaving puts it back; a fold
//    never draws the run screen again; Command or Control with the period key aborts.
// 4. Simulate: no fold and no change of package loads its frame again.

import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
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
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-panes'));
const HEADED = args.includes('--headed');
const WIDTHS = (flag('--widths') ?? '1280,1440,1728').split(',').map(Number).filter(Boolean);
fs.mkdirSync(SHOTS, { recursive: true });
const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-panes-data-'));
const PROJECT = path.join(DATA, 'project.hforge');
const CORPUS = path.join(ROOT, 'testdata', 'hforge_corpus');
fs.copyFileSync(path.join(CORPUS, fs.readdirSync(CORPUS).filter((f) => /^schema\d+\.hforge$/.test(f)).sort((a, b) => Number(/\d+/.exec(b)[0]) - Number(/\d+/.exec(a)[0]))[0]), PROJECT);
const { shot, shots } = screenshots(SHOTS, flag('--prefix') ?? 'panes');

const children = [];
process.on('exit', () => {
	for (const c of children) if (c.exitCode === null) c.kill('SIGTERM');
	fs.rmSync(DATA, { recursive: true, force: true, maxRetries: 5 });
});
process.on('SIGINT', () => process.exit(130));

const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok, detail });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
	if (!ok) throw new Error(`check failed: ${name} ${detail}`);
}
/** A check of something that comes in a moment: one that never does fails by its name, and not as a script that stopped. */
async function comes(name, test, detail = '') {
	const ok = await waitFor(name, test, 10_000).then(() => true, () => false);
	check(name, ok, detail);
}
const same = (a, b, off = 1.5) => Math.abs(a - b) <= off;

const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();
const focused = (page) => page.evaluate(() => document.activeElement?.getAttribute('data-testid'));
const box = (page, id) => page.locator(`[data-pane="${id}"]`).evaluate((e) => ({ x: e.getBoundingClientRect().x, width: e.getBoundingClientRect().width, height: e.getBoundingClientRect().height, folded: e.dataset.folded === 'true' }));
/** The panes on show, the leftmost first. */
const drawn = (page) => page.locator('[data-pane]').evaluateAll((all) => all.filter((e) => e.getBoundingClientRect().width > 0).sort((a, b) => a.getBoundingClientRect().x - b.getBoundingClientRect().x).map((e) => e.dataset.pane));

// ---- the services ---------------------------------------------------------------------------------
const [analysisPort, shellPort] = [await freePort(), await freePort()];
children.push(spawn(PYTHON, ['-m', 'hertzforge', 'serve', '--port', String(analysisPort)], { cwd: ROOT, stdio: 'ignore', env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA, PYTHONPATH: path.join(ROOT, 'src') } }));
children.push(spawn(process.execPath, [path.join(ROOT, 'ui', 'node_modules', 'vite', 'bin', 'vite.js'), 'dev', '--host', '127.0.0.1', '--port', String(shellPort), '--strictPort'], { cwd: path.join(ROOT, 'ui'), stdio: 'ignore' }));
await waitFor('the analysis service', () => new Promise((resolve) => {
	const s = net.connect(analysisPort, '127.0.0.1', () => {
		s.end();
		resolve(true);
	});
	s.on('error', () => resolve(false));
}));
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok);
const MOCK = `http://127.0.0.1:${shellPort}/?mock=1&mock_speed=10`;
const REAL = `http://127.0.0.1:${shellPort}/?control=none&analysis=ws://127.0.0.1:${analysisPort}/`;

// the browser HERTZFORGE_CHROME names, else the installed Chrome
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !HEADED });

const wrong = [];
async function opened(url, width, theme) {
	const ctx = await browser.newContext({ viewport: { width, height: 900 } });
	const page = await ctx.newPage();
	page.setDefaultTimeout(10_000);
	page.on('pageerror', (e) => wrong.push(String(e)));
	await page.addInitScript((file) => {
		globalThis.__TAURI__ = { dialog: { open: async () => file, ask: async () => true, save: async () => null } };
	}, PROJECT);
	// the address names a package, so the page opens there and not on the landing page
	await page.goto(`${url}&theme=${theme}#signals`);
	await tid(page, 'station-unnamed').click({ timeout: 60_000 }); // the dev server's first build
	return page;
}
async function go(page, workspace) {
	await tid(page, `rail-${workspace}`).click();
	await waitFor(`the ${workspace} workspace`, async () => (await tid(page, `rail-${workspace}`).getAttribute('aria-current')) === 'page');
	await page.waitForTimeout(400);
}

/** A pane folded and opened, from the pointer and the keyboard, and sized every way its edge answers. */
async function exercised(page, id, at) {
	const name = `${at}, ${id}`;
	const spec = await page.locator(`[data-pane="${id}"]`).evaluate((e) => ({ side: ['left', 'right', 'bottom'].find((s) => e.classList.contains(s)) }));
	const across = spec.side !== 'bottom';
	const size = async () => (await box(page, id))[across ? 'width' : 'height'];
	const wasFolded = (await box(page, id)).folded;
	if (wasFolded) await tid(page, `pane-open-${id}`).click();
	const open = await size();

	await tid(page, `pane-fold-${id}`).click();
	await page.waitForTimeout(50);
	const strip = await size();
	check(`${name}: folds to a strip, which has the focus`, strip <= 34 && (await focused(page)) === `pane-open-${id}` && (await tid(page, `pane-open-${id}`).getAttribute('aria-expanded')) === 'false', `${open} to ${strip} px`);
	const title = await tid(page, `pane-open-${id}`).evaluate((e) => ({ name: e.getAttribute('aria-label') ?? '', seen: e.innerText.trim() }));
	check(`${name}: the strip keeps its name`, title.name.startsWith('Open ') && title.seen.toLowerCase().includes(title.name.replace('Open ', '').split(':')[0].split(',')[0].toLowerCase()), JSON.stringify(title));
	await page.keyboard.press('Enter');
	await page.waitForTimeout(50);
	check(`${name}: opens by the keyboard as it was`, same(await size(), open) && (await focused(page)) === `pane-fold-${id}`, `${await size()} px`);

	const edge = tid(page, `pane-edge-${id}`);
	if (await edge.count()) {
		const grow = across ? (spec.side === 'left' ? 'ArrowRight' : 'ArrowLeft') : 'ArrowUp';
		const less = across ? (spec.side === 'left' ? 'ArrowLeft' : 'ArrowRight') : 'ArrowDown';
		await edge.focus();
		await page.keyboard.press(grow);
		await page.waitForTimeout(50);
		const one = await size();
		await page.keyboard.press(`Shift+${grow}`);
		await page.waitForTimeout(50);
		const far = await size();
		await page.keyboard.press(less);
		await page.waitForTimeout(50);
		check(`${name}: the arrow keys size it, further with Shift`, same(one - open, 16) && same(far - one, 64) && same(far - (await size()), 16) && same(Number(await edge.getAttribute('aria-valuenow')), await size()), `${open}, ${one}, ${far}, ${await size()} px`);
		const before = await size();
		const at0 = await edge.boundingBox();
		const [x, y] = [at0.x + at0.width / 2, at0.y + at0.height / 2];
		const way = spec.side === 'left' ? 1 : -1;
		await page.mouse.move(x, y);
		await page.mouse.down();
		await page.mouse.move(x + (across ? way * 20 : 0), y + (across ? 0 : way * 20), { steps: 4 });
		await page.mouse.up();
		await page.waitForTimeout(50);
		check(`${name}: a drag of its edge sizes it`, same(Math.abs((await size()) - before), 20, 2.5), `${before} to ${await size()} px`);
		await edge.dblclick();
		await page.waitForTimeout(50);
		check(`${name}: a double-click gives the default size`, same(await size(), open), `${await size()} px`);
	}
	if (wasFolded) await tid(page, `pane-fold-${id}`).click();
}

/** What runs past the window's side. */
const past = (page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

/** The panes of the package on show: their order, each one worked, and the state kept across a reload. */
async function package_(page, workspace, width, theme, expected, extra = async () => {}) {
	const at = `${workspace} ${width} ${theme}`;
	await go(page, workspace);
	await extra(page);
	const panes = await drawn(page);
	check(`${at}: the panes`, panes[0] === 'project' && expected.every((e) => panes.includes(e)), panes.join(', '));
	const menu = await tid(page, 'package-menu').boundingBox();
	const project = await box(page, 'project');
	check(`${at}: the project pane is the leftmost and the menu is beside it`, project.x === 0 && same(menu.x, project.width), `project ${project.width} px, menu at ${menu.x}`);
	for (const id of panes) await exercised(page, id, at);
	check(`${at}: nothing runs past the window with every pane as it was`, (await past(page)) <= 0);
	await shot(page, `${workspace}_${width}_${theme}`);

	await tid(page, 'pane-edge-project').focus();
	await page.keyboard.press('Shift+ArrowRight');
	await page.waitForTimeout(100); // a wider project can fold the Summary by itself
	const sized = (await box(page, 'project')).width;
	for (const id of panes) if (id !== 'project' && !(await box(page, id)).folded) await tid(page, `pane-fold-${id}`).click();
	await tid(page, 'pane-fold-menu').click();
	check(`${at}: the menu folds to its icons`, (await tid(page, 'package-menu').boundingBox()).width <= 48 && (await focused(page)) === 'pane-open-menu' && (await tid(page, 'rail-report').isVisible()));
	await page.waitForTimeout(100);
	await page.reload();
	await tid(page, 'pane-open-menu').waitFor();
	await go(page, workspace);
	await extra(page);
	const after = {};
	for (const id of await drawn(page)) after[id] = await box(page, id);
	check(`${at}: a reload keeps what was folded and the size`, same(after.project.width, sized) && panes.every((id) => id === 'project' || after[id]?.folded) && (await tid(page, 'pane-open-menu').getAttribute('aria-expanded')) === 'false', `project ${after.project.width} of ${sized} px`);
	await shot(page, `${workspace}_${width}_${theme}_folded`);
	await tid(page, 'pane-open-menu').click();
	for (const id of panes) if (id !== 'project' && id !== 'console') await tid(page, `pane-open-${id}`).click();
	await tid(page, 'pane-edge-project').dblclick();
}

/** The channel table of a setup: whole, or with a line that says it scrolls. */
async function tableWhole(page) {
	const t = await page.locator('.aq-scroll').first().evaluate((e) => ({ over: e.scrollWidth - e.clientWidth, right: e.getBoundingClientRect().right }));
	const said = await tid(page, 'more-across').isVisible();
	const summary = await box(page, 'summary');
	return { ok: (t.over <= 1 || said) && t.right <= summary.x + 1, detail: `${t.over} px over, ${said ? 'said' : 'not said'}, summary ${summary.folded ? 'folded' : 'open'}` };
}
const setup = async (page) => {
	const type = tid(page, 'test-type-random');
	const claim = tid(page, 'claim');
	await waitFor('the test types or a setup', async () => (await type.isVisible()) || (await tid(page, 'channel-more-0').isVisible()));
	if (await type.isVisible()) await type.click();
	await waitFor('the setup', () => tid(page, 'channel-more-0').isVisible());
	if (await claim.isVisible()) await claim.click();
	await page.waitForTimeout(300);
};

let failed = null;
let page = null;
try {
	for (const width of WIDTHS)
		for (const theme of ['dark', 'light']) {
			page = await opened(MOCK, width, theme);
			await go(page, 'acquire');
			await setup(page);
			const table = await tableWhole(page);
			check(`setup ${width} ${theme}: no column of the channel table is cut off unsaid with the project open`, table.ok, table.detail);
			await package_(page, 'acquire', width, theme, ['project', 'summary'], setup);
			await package_(page, 'simulate', width, theme, ['project', 'simulation']);
			await page.context().close();

			page = await opened(REAL, width, theme);
			await tid(page, 'project-select').click();
			await page.getByText('Open', { exact: true }).first().click();
			await waitFor('the project', async () => (await page.locator('[data-testid^="object-"]').count()) > 0);
			await package_(page, 'signals', width, theme, ['project', 'actions', 'console']);
			check(`signals ${width} ${theme}: the tree is there after the reload`, (await page.locator('[data-testid^="object-"]').count()) > 0);
			await package_(page, 'specify', width, theme, ['project', 'environment', 'derivation']);
			await package_(page, 'report', width, theme, ['project', 'report']);
			await tid(page, 'runlog-toggle').click();
			// beside an open project the narrowest window has less room than the keys below ask for
			await tid(page, 'pane-fold-project').click();
			await exercised(page, 'runlog', `run log ${width} ${theme}`);
			await page.context().close();
		}

	// ---- a run ------------------------------------------------------------------------------------
	page = await opened(MOCK, 1440, 'dark');
	await go(page, 'acquire');
	await setup(page);
	await tid(page, 'act-apply').click();
	await waitFor('the setup applied', async () => (await tid(page, 'run-state').getAttribute('data-state')) === 'configured');
	await tid(page, 'proceed-to-run').click();
	await comes('the project pane folds itself for the Run step', async () => (await box(page, 'project')).folded);
	await tid(page, 'pane-open-project').click();
	await tid(page, 'act-arm').click();
	await page.waitForTimeout(500);
	await tid(page, 'act-start').click();
	await tid(page, 'review-proceed').click({ timeout: 20_000 });
	await waitFor('the run', async () => (await tid(page, 'run-state').getAttribute('data-state')) === 'running');
	check('opened by the person, it stays open as the run starts', !(await box(page, 'project')).folded);
	await tid(page, 'dock').evaluate((e) => (globalThis.__dock = e));
	await tid(page, 'pane-fold-project').click();
	await tid(page, 'pane-fold-menu').click();
	await tid(page, 'pane-open-menu').click();
	check('a fold never draws the run screen again', await page.evaluate(() => globalThis.__dock.isConnected));
	check('Stop and Abort are in sight', (await tid(page, 'act-stop').isVisible()) && (await tid(page, 'act-abort').isVisible()));
	await shot(page, 'run_live');
	await go(page, 'report');
	check('leaving the run puts the project pane back', !(await box(page, 'project')).folded);
	await go(page, 'acquire');
	check('coming back to the run folds it again', (await box(page, 'project')).folded);
	await tid(page, 'pane-open-project').focus();
	await page.keyboard.press('ControlOrMeta+.');
	await waitFor('the abort', async () => !/^(running|armed)$/.test(await tid(page, 'run-state').getAttribute('data-state')));
	check('the abort keys abort with the focus on a folded pane', true, await tid(page, 'run-state').getAttribute('data-state'));

	// ---- Simulate's frame -------------------------------------------------------------------------
	await go(page, 'simulate');
	const frame = page.locator('iframe').first();
	await frame.waitFor();
	await page.waitForTimeout(1500);
	await frame.evaluate((e) => (e.contentWindow.__kept = 1));
	for (const id of ['simulation', 'project']) {
		await tid(page, `pane-fold-${id}`).click();
		await tid(page, `pane-open-${id}`).click();
	}
	await go(page, 'signals');
	await go(page, 'simulate');
	check('no fold and no change of package loads the simulation again', await frame.evaluate((e) => e.contentWindow.__kept === 1));
	const inside = page.frameLocator('iframe');
	const there = (id) => inside.locator(`[data-testid="${id}"]`).first();
	await there('test-type-random').click();
	check('a simulation being set up leaves the project pane as it was', !(await box(page, 'project')).folded);
	// the mock has no simulation service, so the frame only looks; the Run step is what is on show all the same
	await there('proceed-to-run').click();
	await comes("Simulate's project pane folds itself while a simulation is on show", async () => (await box(page, 'project')).folded);
	await shot(page, 'simulation_run');
	await go(page, 'signals');
	check('leaving the simulation puts the project pane back', !(await box(page, 'project')).folded);
	check('nothing went wrong in the page', wrong.length === 0, wrong.join('; '));
} catch (e) {
	failed = e;
	// a script that stops early says so as a check that failed, whatever stopped it
	results.push({ name: 'the script ran to its end', ok: false });
	console.log(`FAIL  the script ran to its end  (${String(e).split('\n')[0]})`);
	console.error(e);
	if (page) await shot(page, 'failed').catch(() => {});
} finally {
	await browser.close();
}
const n = results.filter((r) => r.ok).length;
console.log(`\n${n} of ${results.length} checks passed${failed ? '; stopped on a failure' : ''}. ${shots.length} screenshots in ${SHOTS}`);
process.exit(failed ? 1 : 0);
