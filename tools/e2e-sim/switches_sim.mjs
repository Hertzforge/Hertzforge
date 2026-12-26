// The shared on/off switch on every setup section of every test type: reaching one with the
// keyboard brings it into view inside its panel, and no page grows a scroll bar of its own.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/switches_sim.mjs [--shots <dir>] [--headed]
//
// It builds and starts `sds-control` (release, loopback, a free port, a temporary data folder) and
// the shell's dev server, opens each test type, and walks its sections. No run is started. A
// switch's checkbox is hidden and placed absolutely; when the switch itself did not hold it, the
// checkbox was placed against the page: the page scrolled past its end and focus moved the page. The
// hidden labels of a panel that does not hold them do the same. The last check puts both styles
// back and sees the page scroll, so the measure is known to see the fault.

import { chromium } from 'playwright-core';
import { execFileSync, spawn } from 'node:child_process';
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
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-switches'));
const HEADED = args.includes('--headed');
fs.mkdirSync(SHOTS, { recursive: true });
const DATA_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-switches-data-'));

// ---- processes --------------------------------------------------------------------------------
const children = [];
const stopAll = () => {
	for (const c of children) if (c.exitCode === null) c.kill('SIGTERM');
};
process.on('exit', stopAll);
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

function start(name, cmd, argv, opts = {}) {
	const child = spawn(cmd, argv, { cwd: ROOT, stdio: ['ignore', 'pipe', 'pipe'], ...opts });
	const log = [];
	const keep = (b) => {
		log.push(b.toString());
		if (log.length > 200) log.shift();
	};
	child.stdout.on('data', keep);
	child.stderr.on('data', keep);
	child.on('exit', (code) => {
		if (code !== 0 && code !== null) console.error(`${name} exited ${code}\n${log.join('')}`);
	});
	children.push(child);
	return { child, log };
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

// ---- checks -----------------------------------------------------------------------------------
const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
}
const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();

/** How far the page itself can scroll, and what focusing each switch on it does. */
const measure = (page) =>
	page.evaluate(() => {
		const doc = document.scrollingElement;
		const over = () => Math.max(0, doc.scrollHeight - doc.clientHeight);
		const bad = [];
		const switches = [...document.querySelectorAll('.aq-switch')].filter((s) => s.offsetParent !== null);
		for (const s of switches) {
			const box = s.querySelector('input');
			box.focus();
			const r = s.getBoundingClientRect();
			const seen = r.top >= 0 && r.bottom <= window.innerHeight;
			if (doc.scrollTop !== 0 || (!box.disabled && !seen)) bad.push(`${s.innerText.trim() || box.dataset.testid}: page at ${doc.scrollTop}, switch at ${Math.round(r.top)}`);
			doc.scrollTop = 0;
		}
		if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
		return { over: over(), switches: switches.length, bad };
	});

// ---- the run ----------------------------------------------------------------------------------
console.log('building the control service (release)');
execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
const exe = path.join(TARGET, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
const [servicePort, shellPort] = [await freePort(), await freePort()];
const service = start('sds-control', exe, ['--simulate', '--port', String(servicePort)], { env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } });
await waitFor('the control service', () => service.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
start('shell', process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(shellPort), '--strictPort'], { shell: process.platform === 'win32' });
const URL_ = `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${servicePort}/&theme=light#acquire`;
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok, 60_000);

const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
const ctx = await browser.newContext({ viewport: { width: 1280, height: 720 } });
let failed = null;
/** Where the most switches are: `[test type, section, how many]`. */
let most = ['', '', 0];

async function open(page, type) {
	await page.goto('about:blank');
	await page.goto(URL_);
	await waitFor('the chooser', () => tid(page, 'test-type-chooser').isVisible());
	await tid(page, `test-type-${type}`).click();
	await waitFor(`the ${type} screen`, async () => !(await tid(page, 'test-type-chooser').isVisible()));
	const claim = tid(page, 'claim');
	if ((await claim.count()) && (await claim.isVisible())) {
		await claim.click();
		await waitFor('control', async () => (await tid(page, 'session-role').getAttribute('data-role')) === 'controller');
	}
}

try {
	const page = await ctx.newPage();
	await page.goto(URL_);
	await waitFor('the chooser', () => tid(page, 'test-type-chooser').isVisible());
	const types = await page.locator('[data-testid="test-type-chooser"] [data-type]').evaluateAll((els) => els.map((e) => e.dataset.type));
	let total = 0;
	for (const type of types) {
		await open(page, type);
		await page.waitForTimeout(500);
		const tabs = await page.locator('[role="tab"][data-testid^="tab-"]').evaluateAll((els) => els.filter((e) => e.offsetParent !== null).map((e) => e.dataset.testid));
		const said = [];
		const bad = [];
		for (const tab of tabs.length ? tabs : ['']) {
			if (tab) await tid(page, tab).click();
			await page.waitForTimeout(400);
			const m = await measure(page);
			const name = tab.replace('tab-', '') || 'screen';
			said.push(`${name} ${m.switches}`);
			if (m.over > 0) bad.push(`${name}: the page scrolls ${m.over} px`);
			bad.push(...m.bad.map((b) => `${name}: ${b}`));
			if (m.switches > most[2]) most = [type, tab, m.switches];
			total += m.switches;
			await page.screenshot({ path: path.join(SHOTS, `switches_${type}_${name}.png`) });
		}
		check(`${type}: every switch comes into view in its panel and the page does not scroll`, bad.length === 0, bad.join('; ') || `switches: ${said.join(', ')}`);
	}
	await open(page, 'random');
	await tid(page, 'configure-open').click();
	await waitFor('the Configure screen', () => tid(page, 'configure-screen').isVisible());
	const conf = await measure(page);
	check('Configure: the same', conf.over === 0 && conf.bad.length === 0, [`${conf.over} px`, ...conf.bad].join('; '));
	check('switches were found', total >= 20, `${total} on ${types.length} screens`);

	await open(page, most[0]);
	if (most[1]) await tid(page, most[1]).click();
	await page.addStyleTag({ content: '.aq-switch, .body { position: static !important; }' });
	await page.waitForTimeout(300);
	const old = await measure(page);
	check('with neither the switch nor its panel holding what is hidden in it, the page scrolls: the measure sees the fault', old.over > 0 || old.bad.length > 0, `${most[0]} ${most[1]}: ${old.over} px; ${old.bad.join('; ')}`);
} catch (err) {
	failed = err;
	console.error(err);
	for (const p of ctx.pages()) await p.screenshot({ path: path.join(SHOTS, 'switches_failure.png') }).catch(() => {});
} finally {
	await browser.close();
	stopAll();
}
const passed = results.filter((r) => r.ok).length;
console.log(`\n${passed} of ${results.length} checks passed; screenshots in ${SHOTS}`);
process.exit(failed || passed !== results.length ? 1 : 0);
