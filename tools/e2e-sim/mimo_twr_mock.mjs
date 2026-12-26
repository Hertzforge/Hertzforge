// MIMO TWR's screens against the shell's own mock control service, driven through the installed
// Chrome the way an operator drives them, every check made on what the screen shows. It needs no
// build: it starts only the shell's dev server (a free port) and stops it.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/mimo_twr_mock.mjs [--shots <dir>] [--headed]
//
// The mock's numbers are made up so that every panel can be seen; nothing here is a measurement.
// Not part of `npm test`.
//
// 1. The chooser offers MIMO TWR.
// 2. The screen opens on Setup and takes control.
// 3. Channels: 5 controls, 3 drives (more controls than drives) and a limit channel with its
//    bound; each drive's ceiling, which has no default.
// 4. Reference: a set imported by its path; its rate, length and columns shown, each column offered
//    to a control by name then by order.
// 5. Identification states its grid spacing and its time; the law panel lists the laws that accept
//    the setup's shape and states the chosen law's limit.
// 6. Proceed to Run applies; Start identifies; the prediction holds; each held control is
//    answered, one each way; Resolve; Proceed; the ladder climbs with falling errors in the grid;
//    the run completes.
// 7. Another page asks the mock for an envelope abort: the end names the control.
//
// Screenshots (1,440 by 900): `mimo_twr_<name>.png`.

import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(name);
	return i >= 0 ? args[i + 1] : undefined;
};
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-mimo-twr'));
const HEADED = args.includes('--headed');
fs.mkdirSync(SHOTS, { recursive: true });

const children = [];
process.on('exit', () => {
	for (const c of children) if (c.exitCode === null) c.kill('SIGTERM');
});
process.on('SIGINT', () => process.exit(130));

function freePort() {
	return new Promise((resolve, reject) => {
		const s = net.createServer();
		s.unref();
		s.on('error', reject);
		s.listen(0, '127.0.0.1', () => {
			const { port } = s.address();
			s.close(() => resolve(port));
		});
	});
}

async function waitFor(what, test, ms = 60_000) {
	const t0 = Date.now();
	for (;;) {
		try {
			if (await test()) return;
		} catch {
			/* not yet */
		}
		if (Date.now() - t0 > ms) throw new Error(`timed out waiting for ${what}`);
		await new Promise((r) => setTimeout(r, 200));
	}
}

const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok, detail });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
	if (!ok) throw new Error(`check failed: ${name} ${detail}`);
}

const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();
const text = async (page, id) => ((await tid(page, id).textContent()) ?? '').replace(/\s+/g, ' ').trim();
const attr = (page, id, name) => tid(page, id).getAttribute(name);
const until = (page, what, fn, ms) => waitFor(what, () => fn(page), ms);

async function shot(page, name) {
	const file = path.join(SHOTS, `mimo_twr_${name}.png`);
	const note = page.locator('[data-testid="note"] button[aria-label="Dismiss"]');
	if (await note.count()) await note.first().click().catch(() => {});
	await page.waitForTimeout(300);
	await page.screenshot({ path: file });
	console.log(`      screenshot ${file}`);
}

/** Every element in the setup or run area that runs past its box sideways, or overlaps text. */
async function clipped(page) {
	return page.evaluate(() => {
		const out = [];
		for (const el of document.querySelectorAll('[data-testid="mimo-twr-screen"] *')) {
			const s = getComputedStyle(el);
			if (s.overflowX === 'visible' && el.scrollWidth > el.clientWidth + 1 && el.clientWidth > 0 && !['svg', 'path'].includes(el.tagName.toLowerCase()) && el.children.length === 0) out.push(`${el.tagName.toLowerCase()} "${(el.textContent ?? '').trim().slice(0, 40)}"`);
		}
		return out.slice(0, 10);
	});
}

async function section(page, id) {
	if (!(await tid(page, `tab-${id}`).isVisible())) await tid(page, 'flow-setup').click();
	await tid(page, `tab-${id}`).click();
}

/** The channel table through its rows: `nc` controls, then `nd` drives, then `nm` monitors. */
async function channelTable(page, nc, nd, nm = 0) {
	await section(page, 'channels');
	await until(page, 'the channel table', async (p) => (await p.locator('[data-testid^="channel-on-"]').count()) >= nc + nd + nm);
	const ctl = [0, ...Array.from({ length: nc - 1 }, (_, k) => k + 2)];
	const drv = [1, ...Array.from({ length: nd - 1 }, (_, k) => nc + 1 + k)];
	const mon = Array.from({ length: nm }, (_, k) => nc + nd + k);
	const states = await page.locator('[data-testid^="channel-on-"]').evaluateAll((els) => els.map((e) => [Number(e.dataset.testid.replace('channel-on-', '')), e.checked]));
	for (const [i, checked] of states) {
		const on = ctl.includes(i) || drv.includes(i) || mon.includes(i);
		if (checked !== on) await page.locator(`[data-testid="channel-on-${i}"]`).setChecked(on, { force: true });
	}
	for (const i of [...ctl, ...drv, ...mon]) if (i > 1) await tid(page, `channel-role-${i}`).selectOption(ctl.includes(i) ? 'control' : drv.includes(i) ? 'drive' : 'monitor');
	await page.waitForTimeout(300);
	if (await tid(page, 'table-apply').isEnabled()) await tid(page, 'table-apply').click();
	await until(page, 'the drives', async (p) => (await p.locator('[data-testid^="mtwr-drive-ceiling-"]').count()) === nd, 20_000);
	for (let i = 0; i < nd; i++) {
		await tid(page, `mtwr-drive-ceiling-${i}`).fill('6');
		await tid(page, `mtwr-drive-ceiling-${i}`).blur();
	}
}

async function pageTo(page, name) {
	await page.locator('[data-testid="page-tabs"]').getByRole('tab', { name, exact: true }).click();
	await until(page, `the ${name} page`, async (p) => (await p.locator('[data-testid="page-tabs"] [role="tab"][aria-selected="true"]').first().innerText()).trim() === name);
}

const runState = (page) => attr(page, 'mtwr-run-view', 'data-state');

const port = await freePort();
children.push(spawn(process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(port), '--strictPort'], { cwd: ROOT, stdio: 'ignore', shell: process.platform === 'win32' }));
const URL_ = (extra = '') => `http://127.0.0.1:${port}/?mock=1&mock_speed=4&theme=light${extra}#acquire`;
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${port}/`)).ok, 60_000);

// the browser HERTZFORGE_CHROME names, else the installed Chrome
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !HEADED });
let failed = null;

async function openScreen(context, extra, structure) {
	const p = await context.newPage();
	p.on('pageerror', (e) => console.log(`      page error: ${e.message}`));
	p.on('console', (m) => m.type() === 'error' && console.log(`      console error: ${m.text()}`));
	await p.goto(URL_(extra));
	await until(p, 'the chooser', async (q) => (await attr(q, 'conn-control', 'data-status')) === 'open' && (await tid(q, 'test-type-chooser').isVisible()));
	await tid(p, 'test-type-mimo_twr').click();
	await until(p, 'the MIMO TWR screen', async (q) => tid(q, 'mimo-twr-screen').isVisible());
	await tid(p, 'claim').click();
	await until(p, 'control', async (q) => (await attr(q, 'session-role', 'data-role')) === 'controller');
	// a run on the simulator is played on a structure chosen with the station
	await tid(p, 'configure-open').click();
	await until(p, 'the station screen', async (q) => tid(q, 'configure-screen').isVisible());
	await tid(p, 'model-twr_structure').selectOption(structure);
	await tid(p, 'station-use').click();
	await until(p, 'the structure in use', async (q) => (await tid(q, 'station-use').isDisabled().catch(() => true)) || !(await tid(q, 'station-use').isVisible()), 20_000);
	await tid(p, 'configure-back').click();
	await until(p, 'the MIMO TWR screen again', async (q) => tid(q, 'mimo-twr-screen').isVisible());
	return p;
}

/** Import a set and give its columns to the controls by hand: none of them is named for a channel. */
async function importSet(p, name) {
	await section(p, 'reference');
	await tid(p, 'mtwr-ref-path').fill(`/data/reference/${name}`);
	await tid(p, 'mtwr-ref-import').click();
	await until(p, 'the set imported', async (q) => tid(q, 'mtwr-ref-facts').isVisible(), 20_000);
	const columns = p.locator('[data-testid^="mtwr-column-"]');
	const controls = await columns.first().locator('option').evaluateAll((els) => els.filter((e) => e.textContent.startsWith('Control ')).map((e) => e.value));
	for (const [k, channel] of controls.entries()) await columns.nth(k).selectOption(channel);
}

try {
	// ---- 1. the chooser ---------------------------------------------------------------------------
	const plain = await browser.newContext({ viewport: { width: 1440, height: 900 } });
	const c = await plain.newPage();
	await c.goto(URL_('&mock_sim=8x4'));
	await until(c, 'the chooser', async (p) => (await attr(p, 'conn-control', 'data-status')) === 'open' && (await tid(p, 'test-type-chooser').isVisible()));
	check('the chooser offers MIMO TWR', (await attr(c, 'test-type-mimo_twr', 'aria-disabled')) !== 'true' && !/coming/i.test(await text(c, 'test-type-mimo_twr')), await text(c, 'test-type-mimo_twr'));
	await plain.close();

	// ---- 2. the screen ------------------------------------------------------------------------------
	const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
	const a = await openScreen(ctx, '&mock_sim=8x4', 'twr-tall-6x3');
	check('MIMO TWR opens on Setup', (await attr(a, 'flow-setup', 'aria-current')) === 'step');

	// ---- 3. channels --------------------------------------------------------------------------------
	await channelTable(a, 5, 3, 1);
	check('the run has 5 controls and 3 drives', (await a.locator('[data-testid^="mtwr-weight-"]').count()) === 5 && (await a.locator('[data-testid^="mtwr-drive-ceiling-"]').count()) === 3);
	const mon = (await a.locator('[data-testid^="mtwr-role-"]').first().getAttribute('data-testid')).replace('mtwr-role-', '');
	await tid(a, `mtwr-role-${mon}`).selectOption('limit');
	await tid(a, `mtwr-limit-peak-on-${mon}`).check();
	await tid(a, `mtwr-limit-peak-${mon}`).fill('5');
	await tid(a, `mtwr-limit-peak-${mon}`).blur();
	check('the limit channel takes its peak bound', !(await tid(a, 'mtwr-channels').innerText()).includes('Give a peak bound'));
	await tid(a, 'mtwr-channels').scrollIntoViewIfNeeded();
	await shot(a, 'setup_channels');
	console.log('      clipped:', JSON.stringify(await clipped(a)));

	// ---- 4. the reference set -------------------------------------------------------------------------
	await importSet(a, 'road_4096hz_5col');
	check('the set states its rate and length', /4096 Hz/.test(await text(a, 'mtwr-ref-facts')) && /32768 frames/.test(await text(a, 'mtwr-ref-facts')), await text(a, 'mtwr-ref-facts'));
	check("the run's rate is the set's", /4096 Hz/.test(await text(a, 'mtwr-rate')));
	const assigned = await a.locator('[data-testid^="mtwr-column-"]').evaluateAll((els) => els.map((e) => e.value));
	check('every control has a column', assigned.filter((v) => v !== '').length >= 5, assigned.join(','));
	await shot(a, 'setup_reference');
	console.log('      clipped:', JSON.stringify(await clipped(a)));

	// ---- 5. identification, the prediction, the law -----------------------------------------------------
	await section(a, 'identification');
	await until(a, 'the grid stated', async (p) => /Hz/.test(await text(p, 'mtwr-id-spacing')) && /at most/i.test(await text(p, 'mtwr-id-time')), 20_000);
	check('identification states its grid spacing and its time', true, `${await text(a, 'mtwr-id-spacing')}; ${await text(a, 'mtwr-id-time')}`);
	await shot(a, 'setup_identification');
	await section(a, 'prediction');
	await shot(a, 'setup_prediction');
	await section(a, 'tolerances');
	await shot(a, 'setup_tolerances');
	await section(a, 'ladder');
	await shot(a, 'setup_ladder');
	await section(a, 'law');
	check('the law states its limit', (await tid(a, 'mtwr-law-limit').count()) === 1 && (await text(a, 'mtwr-law-limit')).length > 20);
	await shot(a, 'setup_law');
	console.log('      clipped:', JSON.stringify(await clipped(a)));

	// ---- 6. the run -----------------------------------------------------------------------------------
	await until(a, 'the setup ready', async (p) => (await attr(p, 'mtwr-ready', 'data-ready')) === 'true', 20_000);
	await tid(a, 'proceed-to-run').click();
	await until(a, 'the setup applied', async (p) => (await attr(p, 'flow-run', 'aria-current')) === 'step', 30_000);
	await tid(a, 'act-start').click();
	await until(a, 'the prediction hold', async (p) => (await runState(p)) === 'held', 30_000);
	const held = await a.locator('[data-testid^="mtwr-hold-"][data-testid$="-reachable"]').evaluateAll((els) => els.map((e) => e.dataset.testid.replace('mtwr-hold-', '').replace('-reachable', '')));
	check('the prediction holds on the controls out of reach', held.length >= 1, held.join(','));
	check('Resolve waits for an answer on every held control', (await attr(a, 'mtwr-hold-resolve', 'aria-disabled')) === 'true');
	await shot(a, 'run_hold');
	const fits = await a.locator('[data-testid="mtwr-table-prediction"] [data-testid="mtwr-prediction-table"]').evaluate((el) => ({ scroll: el.scrollWidth, box: el.clientWidth }));
	check('the prediction fits its panel without scrolling sideways', fits.scroll <= fits.box + 1, `${fits.scroll} in ${fits.box}`);
	await tid(a, `mtwr-hold-${held[0]}-reachable`).check();
	if (held[1]) {
		await tid(a, `mtwr-hold-${held[1]}-widen`).check();
		const g = a.locator(`[data-testid="mtwr-hold-${held[1]}-gate"]`);
		await g.fill('40');
		await g.blur();
	}
	await until(a, 'Resolve offered', async (p) => (await attr(p, 'mtwr-hold-resolve', 'aria-disabled')) === 'false');
	await tid(a, 'mtwr-hold-resolve').click();
	await until(a, 'the review', async (p) => (await runState(p)) === 'review', 20_000);
	await tid(a, 'review-proceed').click();
	await until(a, 'the first plays', async (p) => Number(await attr(p, 'mtwr-run-view', 'data-plays')) >= 3, 60_000);
	await pageTo(a, 'Errors');
	await shot(a, 'run_errors');
	await until(a, 'the run finished', async (p) => (await runState(p)) === 'finished', 120_000);
	check('the run completes', (await attr(a, 'run-end', 'data-outcome')) === 'completed');
	await pageTo(a, 'Controls');
	await shot(a, 'run_controls');
	await pageTo(a, 'Drives');
	await shot(a, 'run_drives');
	await pageTo(a, 'Readings');
	await shot(a, 'run_readings');
	console.log('      clipped:', JSON.stringify(await clipped(a)));

	// ---- 7. an envelope abort ---------------------------------------------------------------------------
	const ctx2 = await browser.newContext({ viewport: { width: 1440, height: 900 } });
	const b = await openScreen(ctx2, '&mock_sim=8x4&mock_twr_trip=envelope', 'twr-linear-4x4');
	await channelTable(b, 4, 4, 0);
	await importSet(b, 'road_4096hz_4col');
	await section(b, 'channels');
	await until(b, 'the setup ready', async (p) => (await attr(p, 'mtwr-ready', 'data-ready')) === 'true', 20_000);
	await tid(b, 'proceed-to-run').click();
	await until(b, 'the setup applied', async (p) => (await attr(p, 'flow-run', 'aria-current')) === 'step', 30_000);
	await tid(b, 'act-start').click();
	await until(b, 'the review', async (p) => (await runState(p)) === 'review', 30_000);
	await tid(b, 'review-proceed').click();
	await until(b, 'the run finished', async (p) => (await runState(p)) === 'finished', 60_000);
	const why = await text(b, 'mtwr-stopped');
	check('the end names the control that left its envelope', /Control \S+ left its envelope's abort band/.test(why), why);
	await shot(b, 'run_envelope_abort');
} catch (e) {
	failed = e;
	console.error(e);
} finally {
	await browser.close();
}
const n = results.filter((r) => r.ok).length;
console.log(`\n${n} of ${results.length} checks passed${failed ? '; stopped on a failure' : ''}. Screenshots in ${SHOTS}`);
process.exit(failed ? 1 : 0);
