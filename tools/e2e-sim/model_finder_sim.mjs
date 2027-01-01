// The Model Finder on the simulator, end to end: the real control service, the real analysis
// service and the shell, driven through the installed Chrome, every check made on what the screen
// shows.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/model_finder_sim.mjs [--python <python with hertzforge installed>]
//                                           [--exe <built sds-control>] [--shots <dir>] [--headed]
//
// Without --exe it builds `sds-control` (release). It starts that (simulations only, loopback, a
// free port, a data root of its own), `python -m hertzforge serve` and the shell's dev server, and
// stops them. The simulator plays a structure of two gauges and one drive from a plant file, faster
// than real time. Not part of `npm test`.
//
// 0. A person's first run, from the setup the screen opens with: it starts with only the article named,
//    its example values say so, another tab and another workspace show the run, and the abort key ends it.
// 1. Setup on every tab; the plan and what it costs, from the service. A setup error is said on
//    its field. The setup is saved by name and opened again. A protection is turned off and on again,
//    and the ceiling raised, each with a reason. Then a whole climb: the running response of the burst
//    that plays against its limit, what each level is predicted to take, the bursts to come, every
//    gauge against the drive, each burst against its prediction with its verdict, the surveys over each other,
//    the model stored, and opened on its own page in Signals. In a second climb a person lowers the
//    ceiling typed for the article: it asks for a name and a reason, and no level over it is played.
// 2. The same on a structure whose resonance moves a long way with level: a step is abrupt, the
//    run holds with the drives at zero, asks for a reason, and goes on once a person gives one,
//    to its end. In another run the screen that only watches stops the held run.
// 3. A small structure near the simulator's noise, climbed from a very low level: a step cannot be
//    judged, the run holds for a person, and the climb is ended there. Then a test so small that its
//    limit is in the noise: the run ends by name before its climb, says what to do, stores no model.
//    Then a climb short of drive, one short of budget, and an article still on its way back at the end.
// 4. What only a fault shows: a debug build of the control service, whose simulated gauges a file
//    changes while it runs. An article different at the end, surveyed again: stopped, still
//    different, then back; a gauge set aside; a limit gauge that never read and one that fell quiet
//    in the climb; a run whose folder is deleted under it; a structure that does not fit its channels.
//    The project is still open after the page is reloaded.
// 5. A hardware station, emulated by the shell's own mock control service: the screen says
//    Simulator Only in the service's words, and does not offer to start.
//
// Every state is taken in both themes, the dark one from a second screen that only watches:
// `<prefix>_<name>_<theme>.png` (1,440 by 900, prefix `finder`).

import { chromium } from 'playwright-core';
import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { freePort, openPane } from './harness.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(name);
	return i >= 0 ? args[i + 1] : undefined;
};
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-model-finder'));
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const PREFIX = flag('--prefix') ?? 'finder';
fs.mkdirSync(SHOTS, { recursive: true });
const DATA_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-finder-data-'));

// ---- processes --------------------------------------------------------------------------------
const children = [];
const stopAll = () => {
	for (const c of children) if (c.exitCode === null) c.kill('SIGTERM');
};
process.on('exit', stopAll);
process.on('SIGINT', () => process.exit(130));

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

async function waitFor(what, test, ms = 60_000, every = 200) {
	const t0 = Date.now();
	for (;;) {
		try {
			if (await test()) return;
		} catch {
			/* not yet */
		}
		if (Date.now() - t0 > ms) throw new Error(`timed out waiting for ${what}`);
		await new Promise((r) => setTimeout(r, every));
	}
}

// ---- checks -----------------------------------------------------------------------------------
const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok, detail });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
	if (!ok) throw new Error(`check failed: ${name} ${detail}`);
}

const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();
const text = async (page, id) => ((await tid(page, id).textContent()) ?? '').replace(/\s+/g, ' ').trim();
const attr = (page, id, name) => tid(page, id).getAttribute(name);
const until = (page, what, fn, ms, every) => waitFor(what, () => fn(page), ms, every);
const shots = [];

async function shot(page, name, theme) {
	const file = path.join(SHOTS, `${PREFIX}_${name}_${theme}.png`);
	await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
	await page.waitForTimeout(300);
	await page.screenshot({ path: file });
	const kb = Math.round(fs.statSync(file).size / 1024);
	shots.push({ file, kb });
	console.log(`      screenshot ${file} (${kb} kB)`);
}

async function fill(locator, value) {
	await locator.fill(String(value));
	await locator.blur();
}

// ---- the structure ----------------------------------------------------------------------------
/** Two resonances, the first of which moves down by `fraction` as its response reaches `reference`. */
function structure(name, fraction, reference, gain = 1) {
	const body = JSON.stringify({
		kind: 'modal',
		name,
		outputs: [1, 2].map((n) => ({ dof: `${n}X+`, quantity: 'acceleration', unit: 'g' })),
		drives: [{ dof: '5Z+', unit: 'V' }],
		modes: [
			{ f_hz: 95, q: 9, drive_shape: [1], output_shape: [0.8 * gain, 0.5 * gain] },
			{ f_hz: 150, q: 10, drive_shape: [1], output_shape: [0.6 * gain, -0.7 * gain] }
		],
		discretization: { kind: 'fitted', band_hz: 400 },
		...(fraction ? { softening: { modes: [0], reference_rms: [reference], fraction } } : {})
	});
	const file = path.join(DATA_ROOT, `${name}.json`);
	fs.writeFileSync(file, body);
	return { path: file, sha256: createHash('sha256').update(body).digest('hex') };
}

const row = (index, role, node, direction, description) => ({
	index,
	enabled: true,
	description,
	role,
	physical: null,
	interface: 'single_ended',
	iepe_bias_v: null,
	units: role === 'drive' ? 'V' : 'g',
	sensitivity_mv_per_eu: role === 'drive' ? 1000 : 100,
	range_max: role === 'drive' ? 10 : 100,
	polarity: 'positive',
	control_group: null,
	abort: { accel_g: null, velocity_ips: null, displacement_mil: null },
	node,
	direction,
	...(role === 'drive' ? {} : { channel_type: 'acceleration' })
});
const ROWS = [row(1, 'control', 1, 'X+', 'Base'), row(2, 'monitor', 2, 'X+', 'Cover'), row(3, 'drive', 5, 'Z+', 'Shaker')];

/** Calls on a connection of its own that holds control, and what ends it. */
async function seat(port) {
	const ws = new WebSocket(`ws://127.0.0.1:${port}/`);
	const pending = new Map();
	let id = 0;
	await new Promise((resolve, reject) => {
		ws.onerror = () => reject(new Error('cannot reach the service'));
		ws.onmessage = (m) => {
			if (typeof m.data !== 'string') return;
			const v = JSON.parse(m.data);
			if (v.type === 'hello') resolve();
			else if (v.type === 'response') {
				const p = pending.get(v.id);
				pending.delete(v.id);
				if (v.error) p?.reject(new Error(`${p.method} ${v.error.reason}: ${v.error.message}`));
				else p?.resolve(v.result);
			}
		};
	});
	const call = (method, params = {}) =>
		new Promise((resolve, reject) => {
			pending.set(++id, { resolve, reject, method });
			ws.send(JSON.stringify({ type: 'request', id, method, params }));
		});
	// a page closed just before may still hold control: the service lets go when it sees the connection end
	for (const until = Date.now() + 10_000; ; ) {
		try {
			await call('session.claim', { name: 'Station setup' });
			break;
		} catch (e) {
			if (!/controller_held/.test(e.message) || Date.now() > until) throw e;
			await new Promise((r) => setTimeout(r, 100));
		}
	}
	const leave = async () => {
		await call('session.release');
		ws.close();
	};
	return { call, leave };
}

/** Put a structure and its channel table on the service from a connection of its own, then let go. */
async function station(port, plant, speed, table = ROWS, then = null, params = {}) {
	const { call, leave } = await seat(port);
	await call('station.select', { kind: 'sim', simulator: { plant, speed } });
	const { revision } = await call('channels.get');
	await call('channels.set', { revision, channels: table });
	const said = then ? await call(then, params).catch((e) => e.message) : null;
	await leave();
	return said;
}

const KEY = 'hertzforge.acquire.model_finder.setup.v1';
const flat = (g2) => ({ all: [64, 176].map((freq_hz) => ({ freq_hz, kind: 'psd', psd_g2_hz: g2, slope_db_oct: 0, alarm_db: null, abort_db: null })) });
/** The setup draft the screen opens with: a short frame and a short ladder; the rest is typed or usual. */
const SHAKER = JSON.stringify({ name: 'Small shaker', manufacturer: '', model: '', notes: '', force_random: null, force_sine: null, force_shock: null, max_velocity_ips: { value: 1, basis: 'Peak' }, max_displacement_in_pp: { value: 0.01, basis: 'Peak' }, max_accel_bare_g: { value: 2, basis: 'Peak' }, armature_mass_lb: 1, overturning_moment_limit_lbf_in: null, custom: [] });
const DRAFT = {
	title: 'Bracket Model',
	drives: { 3: { ceiling_vrms: 5, peak_v: 10, abort_vrms: null, shaker_text: SHAKER, moving_mass_lb: 0 } },
	limits: { 2: 0.05 },
	estimation: { fs_hz: 4096, n_pts: 1024 },
	tests: [
		{ name: 'Acceptance', source: 'profile', same: true, tables: flat(0.0005), held: null, path: '' },
		{ name: 'Qualification', source: 'profile', same: true, tables: flat(0.001), held: null, path: '' }
	],
	levels: { ceiling_percent: 75, ladder_db: [-12, -6, 0], burst_frames: 32, growth_cap_db: 3, exposure_budget_s: 60 }
};

const state = (p) => attr(p, 'mf-run', 'data-state');
const steps = (p) => p.locator('[data-testid^="mf-step-"]').evaluateAll((els) => els.map((e) => e.dataset.verdict));

/** Open the Model Finder, and take control unless it is only to watch. */
async function openScreen(ctx, url, claim) {
	const p = await ctx.newPage();
	await p.goto(url);
	await until(p, 'the shell', async () => (await attr(p, 'conn-control', 'data-status')) === 'open');
	await until(p, 'the chooser or the live run', async () => (await tid(p, 'test-type-chooser').isVisible()) || (await tid(p, 'model-finder-screen').isVisible()));
	if (await tid(p, 'test-type-chooser').isVisible()) await tid(p, 'test-type-model_finder').click();
	await until(p, 'the Model Finder screen', () => tid(p, 'model-finder-screen').isVisible());
	if (claim) {
		await tid(p, 'claim').click();
		await until(p, 'control', async () => (await attr(p, 'session-role', 'data-role')) === 'controller');
	}
	return p;
}
const ready = (p) => until(p, 'a setup with nothing missing', async () => (await attr(p, 'mf-ready', 'data-ready')) === 'true', 60_000);
const drawn = (p, id) => until(p, `${id} drawn`, () => p.locator(`[data-testid="${id}"] canvas`).first().isVisible(), 30_000);
/** What is on screen is reached without the page itself scrolling sideways or down. */
const fits = (p) => p.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth && document.documentElement.scrollHeight <= window.innerHeight);
/** Stop is on the screen, whole, wherever the climb is scrolled to. */
async function stopInReach(p) {
	await p.locator('.climb .scroll').evaluate((e) => (e.scrollTop = e.scrollHeight));
	const box = await tid(p, 'act-stop').boundingBox();
	await p.locator('.climb .scroll').evaluate((e) => (e.scrollTop = 0));
	return !!box && box.y >= 0 && box.y + box.height <= 900 && (await tid(p, 'act-stop').isVisible());
}

// ---- the services -----------------------------------------------------------------------------
let exe = flag('--exe');
if (!exe) {
	console.log('building the control service (release)');
	execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
	const target = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
	exe = path.join(target, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
}
// a debug build beside it: only that one can be told that a simulated gauge has failed
let debugExe = flag('--debug-exe');
/** The register of holds the simulator keeps: a file put in its place takes no hold. */
const REGISTER = path.join(DATA_ROOT, 'simulate', 'model_holds');
const breakRegister = () => {
	fs.mkdirSync(REGISTER, { recursive: true });
	fs.renameSync(REGISTER, `${REGISTER}.aside`);
	fs.writeFileSync(REGISTER, 'not a folder');
};
const mendRegister = () => {
	fs.rmSync(REGISTER);
	fs.renameSync(`${REGISTER}.aside`, REGISTER);
};
/** Arm, and then Start on an armed run, while the register cannot be written. */
const registerRefusesStart = async (p) => {
	const refused = async (what, left) => {
		await until(p, `the refusal of ${what}`, (q) => tid(q, 'refusal').isVisible(), 30_000);
		const said = await text(p, 'refusal');
		check(`${what} is refused while the register of holds cannot be written: what happened, that nothing was played and what to check`, (await attr(p, 'refusal', 'data-reason')) === 'model_hold_not_recorded' && /Nothing was played by this request/.test(said) && /has room.*model_holds may be written/s.test(said) && (await state(p)) === left, said);
	};
	breakRegister();
	await tid(p, 'act-arm').click();
	await refused('Arm', 'configured');
	mendRegister();
	await tid(p, 'act-arm').click();
	await until(p, 'the run armed', async (q) => (await state(q)) === 'armed', 30_000);
	breakRegister();
	await tid(p, 'act-start').click();
	await refused('Start', 'armed');
	await shot(p, 'register_refused_start', 'light');
	mendRegister();
};
if (!debugExe) {
	console.log('building the control service (debug)');
	execFileSync('cargo', ['build', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
	const target = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
	debugExe = path.join(target, 'debug', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
}
const [servicePort, analysisPort, shellPort] = [await freePort(), await freePort(), await freePort()];
const ENV = { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT, PYTHONPATH: path.join(ROOT, 'src') };
const service = start('sds-control', exe, ['--simulate', '--port', String(servicePort)], { env: ENV });
await waitFor('the control service', () => service.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
start('analysis', PYTHON, ['-m', 'hertzforge', 'serve', '--port', String(analysisPort)], { env: ENV });
await waitFor('the analysis service', () => new Promise((resolve) => {
	const s = net.connect(analysisPort, '127.0.0.1', () => {
		s.end();
		resolve(true);
	});
	s.on('error', () => resolve(false));
}));
start('shell', process.execPath, [path.join(ROOT, 'ui', 'node_modules', 'vite', 'bin', 'vite.js'), 'dev', '--host', '127.0.0.1', '--port', String(shellPort), '--strictPort'], { cwd: path.join(ROOT, 'ui') });
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok);
let controlPort = servicePort;
const url = (theme) => `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${controlPort}/&analysis=ws://127.0.0.1:${analysisPort}/&theme=${theme}#acquire`;

const browser = await chromium.launch({ channel: 'chrome', headless: !args.includes('--headed') });
const contexts = {};
const errors = [];
for (const theme of ['light', 'dark']) {
	const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
	await ctx.addInitScript(([key, draft]) => {
		if (location.protocol === 'about:') return;
		if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(draft));
	}, [KEY, DRAFT]);
	ctx.on('weberror', (e) => errors.push(`${theme}: ${e.error().message}`));
	contexts[theme] = ctx;
}
/** The state shown on the driving screen and on the one that watches, each in its theme. */
let light, dark;
async function both(name, prepare = async () => {}) {
	for (const [p, theme] of [[light, 'light'], [dark, 'dark']]) {
		await prepare(p);
		await shot(p, name, theme);
	}
}
let failed = null;

try {
	// ---- 0: a person's first run, from the setup the screen opens with -------------------------------
	const first = await browser.newContext({ viewport: { width: 1440, height: 900 } });
	first.on('weberror', (e) => errors.push(`first: ${e.error().message}`));
	// a service of its own, as a person first meets it: its own channel table and no structure given
	const firstPort = await freePort();
	const fresh = start('sds-control (first run)', exe, ['--simulate', '--port', String(firstPort)], { env: ENV });
	await waitFor('the first control service', () => fresh.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
	const firstUrl = url('light').replace(`:${servicePort}/`, `:${firstPort}/`);
	light = await openScreen(first, firstUrl, true);
	check('the first screen says what the run does to the article', /shakes the article/.test(await text(light, 'mf-does')), await text(light, 'mf-does'));
	await light.setViewportSize({ width: 1280, height: 640 });
	// every box the shell does not mean to scroll stays at its top, with a switch far down the page in hand
	const slid = () => light.evaluate(() => [document.scrollingElement, ...document.querySelectorAll('*')].filter((e) => e.scrollTop > 0 && !/auto|scroll/.test(getComputedStyle(e).overflowY)).map((e) => `${e.tagName}.${e.className} ${e.scrollTop}`));
	const moved = [];
	for (const box of await light.locator('.aq-switch:has(input:enabled):visible').all())
		for (const _ of [1, 2]) {
			await box.click();
			moved.push(...(await slid()));
		}
	for (let i = 0; i < 60; i++) {
		await light.keyboard.press('Tab');
		moved.push(...(await slid()));
	}
	check('using a switch and tabbing through the page leave the shell where it was', !moved.length, moved.slice(0, 2).join('; '));
	await light.setViewportSize({ width: 1440, height: 900 });
	await tid(light, 'tab-channels').click();
	await tid(light, 'tab-article').click();
	await fill(tid(light, 'mf-id-design'), 'First Article');
	await until(light, 'the first setup ready to send', async (p) => (await attr(p, 'proceed-to-run', 'aria-disabled')) !== 'true' && /Not checked yet|Nothing is missing/.test(await tid(p, 'model-finder-screen').innerText()), 30_000);
	check('a setup the service has not seen says it is not checked', /Not checked yet.*Apply Setup/s.test(await text(light, 'mf-unchecked')), await text(light, 'mf-unchecked'));
	await tid(light, 'tab-tests').click();
	check('the values the screen filled in are marked as examples', /Example, Not Yet Set/.test(await text(light, 'mf-example')), await text(light, 'mf-example'));
	await shot(light, 'first_tests', 'light');
	await tid(light, 'proceed-to-run').click();
	await until(light, 'what Start is about to do', (p) => tid(p, 'mf-before').isVisible(), 30_000);
	check('beside Start: how high, how long, and what ends it', /of the highest test/.test(await text(light, 'mf-before')) && /closing survey/.test(await text(light, 'mf-before')), await text(light, 'mf-before'));
	await shot(light, 'first_before', 'light');
	await registerRefusesStart(light);
	await tid(light, 'act-start').click();
	await until(light, 'the first survey playing', async (p) => (await attr(p, 'mf-run', 'data-part')) === 'opening_survey_1', 60_000, 50);
	await until(light, 'the survey counting', async (p) => /Frame \d+ of \d+/.test(await text(p, 'mf-playing')) && !/^0 s/.test(await text(p, 'run-driven')), 30_000);
	check('a survey counts its frames and the time driven', true, `${await text(light, 'mf-playing')}; ${await text(light, 'run-driven')}`);
	const ink = await tid(light, 'act-abort').evaluate((e) => [e, e.querySelector('kbd')].map((x) => x && getComputedStyle(x).color + ' on ' + getComputedStyle(x).backgroundColor));
	const seen = (el) => { const b = el.getBoundingClientRect(); const at = (y) => el.contains(document.elementFromPoint(b.x + b.width / 2, y)); return b.height > 20 && at(b.y + 3) && at(b.bottom - 3); };
	for (const verb of ['act-stop', 'act-abort']) check(`${verb} is seen whole`, await tid(light, verb).evaluate(seen));
	await tid(light, 'mf-run').evaluate((e) => e.querySelector('.scroll').scrollTo(0, 9999));
	check('Abort is still seen whole with the page scrolled to its end', await tid(light, 'act-abort').evaluate(seen));
	check('Abort is filled and names its key', !/rgba\(0, 0, 0, 0\)$/.test(ink[0]), ink.join('; '));
	const second = await first.newPage();
	await second.goto(firstUrl.replace('#acquire', '#signals'));
	await until(second, 'the live run in the top bar of a second tab', (p) => tid(p, 'run-pill-abort').isEnabled(), 30_000);
	await shot(second, 'second_tab_live', 'light');
	await second.close();
	await light.evaluate(() => (location.hash = '#signals'));
	await until(light, 'the live run in the top bar of another workspace', (p) => tid(p, 'run-pill-abort').isVisible(), 30_000);
	check('away from the run its state and Abort are in the top bar', /Model Finder/i.test(await light.locator('.runpill').first().innerText()), await light.locator('.runpill').first().innerText());
	await light.keyboard.press('Control+.');
	await until(light, 'the top bar quiet again', async (p) => !(await tid(p, 'run-pill-abort').isVisible()), 20_000);
	await light.evaluate(() => (location.hash = '#acquire'));
	await until(light, 'the end', async (p) => (await state(p)) === 'finished', 20_000);
	check('what the abort broke off is named as left out, with who aborted it and how long it was driven', (await attr(light, 'mf-end-left-out', 'data-ended-by')) === 'abort' && /Not Finished, Left Out/.test(await text(light, 'mf-end-left-out')) && /Aborted by .*Driven For\s*[\d.]+ s/s.test(await text(light, 'mf-end-left-out')), await text(light, 'mf-end-left-out'));
	await shot(light, 'end_left_out', 'light');
	check('the abort key ends the run from another workspace', (await attr(light, 'mf-end', 'data-outcome')) === 'aborted', await text(light, 'mf-end'));
	await tid(light, 'act-reset').click();
	await until(light, 'the run put away', async (p) => (await state(p)) !== 'finished', 20_000);
	await first.close();
	fresh.child.kill('SIGTERM');

	// ---- 1: the setup -------------------------------------------------------------------------------
	await station(servicePort, structure('Bracket', 0.02, 8e-6), 4);
	light = await openScreen(contexts.light, url('light'), true);
	dark = await openScreen(contexts.dark, url('dark'), false);
	const tab = (id) => async (p) => {
		await tid(p, `tab-${id}`).click();
		await p.waitForTimeout(300);
	};
	await tab('article')(light);
	await openPane(light, 'summary');
	check('with no design named the screen says what is left, and does not apply', /Article & Setup: 1 error/.test(await text(light, 'mf-ready')) && (await attr(light, 'proceed-to-run', 'aria-disabled')) === 'true', await text(light, 'mf-ready'));
	for (const p of [light, dark]) {
		await tab('article')(p);
		await fill(tid(p, 'mf-id-design'), 'Bracket');
		await fill(tid(p, 'mf-id-revision'), 'A');
		await fill(tid(p, 'mf-id-serial'), 'SN 0007');
		await ready(p);
	}
	await both('setup_channels', tab('channels'));
	await both('setup_article', tab('article'));
	await both('setup_tests', tab('tests'));
	check('the service says which test the bursts are shaped to', /Qualification.*Shaped to this test/.test(await text(light, 'mf-series')), await text(light, 'mf-series'));
	await tab('levels')(light);
	await fill(tid(light, 'mf-ladder'), '-6, -12, 0');
	await until(light, 'the refusal of a ladder that falls', async (p) => /Levels: \d error/.test(await text(p, 'mf-ready')), 30_000);
	const levels = await tid(light, 'model-finder-screen').innerText();
	check('a falling ladder is refused in words beside it', /Each level is above the one before it/.test(levels));
	await shot(light, 'setup_levels_refused', 'light');
	await fill(tid(light, 'mf-ladder'), '-12, -6, 0');
	await ready(light);
	const rows = await light.locator('[data-testid="mf-plan"] tbody tr').count();
	check('the plan has two opening surveys, three levels, the closing survey and a total', rows === 7, `${rows} rows; total ${await text(light, 'mf-plan-time')} s, ${await text(light, 'mf-plan-ceiling')} s at the ceiling`);
	check('the plan is read against its budget', /budget of/.test(await text(light, 'mf-plan-budget')), await text(light, 'mf-plan-budget'));
	check('every protection is on for a new setup', (await light.locator('[data-testid^="mf-protection-"][data-on="true"]').count()) === 3);
	check('a protection is not changed before the setup is applied, and it says so', (await attr(light, 'mf-turn-widened_dips', 'aria-disabled')) === 'true', await text(light, 'mf-setting-why'));
	await both('setup_levels', async (p) => {
		await tab('levels')(p);
		await drawn(p, 'mf-plan-plot');
	});
	await both('setup_record', tab('record'));

	// ---- the setup by name, in the project ----
	await tid(light, 'setup-save').click();
	await tid(light, 'setup-save-name').fill('Bracket climb');
	await tid(light, 'setup-save-go').click();
	await until(light, 'the setup saved', async (p) => /Saved as "Bracket climb"/.test(await text(p, 'setup-file-model_finder')), 20_000);
	await tab('levels')(light);
	await fill(tid(light, 'mf-ladder'), '-6, 0');
	await ready(light);
	check('the plan follows the edited ladder', (await light.locator('[data-testid="mf-plan"] tbody tr').count()) === 6);
	await tid(light, 'setup-open').click();
	await light.locator('[data-testid="setup-open-item"]').filter({ hasText: 'Bracket climb' }).first().click();
	await until(light, 'the setup opened', async (p) => (await tid(p, 'mf-ladder').inputValue()) === '-12, -6, 0', 20_000);
	await ready(light);
	check('a saved setup opens by its name with the plan it had', (await light.locator('[data-testid="mf-plan"] tbody tr').count()) === 7 && /Bracket climb/.test(await text(light, 'setup-file-model_finder')), await text(light, 'setup-file-model_finder'));
	await both('setup_named', tab('levels'));

	// ---- a person's settings, on the applied setup ----
	await tab('levels')(light);
	await tid(light, 'act-apply').click();
	await until(light, 'the setup applied', async (p) => (await attr(p, 'run-state', 'data-state')) === 'configured', 30_000);
	await tid(light, 'mf-turn-widened_dips').click();
	check('turning a protection off waits for a reason', await tid(light, 'mf-confirm-widened_dips').isDisabled());
	await tid(light, 'mf-why-widened_dips').fill('Its dips are known from an earlier survey');
	await tid(light, 'mf-confirm-widened_dips').click();
	await until(light, 'the protection off', async (p) => (await attr(p, 'mf-protection-widened_dips', 'data-on')) === 'false', 10_000);
	await openPane(light, 'summary');
	check('a protection turned off is said in words, with who and why', /Off/.test(await text(light, 'mf-protection-widened_dips')) && /earlier survey/.test(await text(light, 'mf-protection-widened_dips')) && /Off: Widened Dips/.test(await text(light, 'mf-summary-protections')), await text(light, 'mf-protection-widened_dips'));
	await tid(light, 'mf-raise').click();
	await tid(light, 'mf-raise-percent').fill('80');
	await tid(light, 'mf-raise-why').fill('The article is a spare');
	await tid(light, 'mf-raise-confirm').click();
	await until(light, 'the ceiling raised', (p) => tid(p, 'mf-ceiling-changed').isVisible(), 10_000);
	check('a ceiling over 75 percent names who set it and why', /80%.*spare/.test(await text(light, 'mf-ceiling-changed')), await text(light, 'mf-ceiling-changed'));
	await until(light, 'the plan at the new ceiling', async (p) => /80% \(/.test(await text(p, 'mf-plan')), 10_000);
	await tid(light, 'mf-protections').scrollIntoViewIfNeeded();
	check('the ceiling in force is the one selected', (await tid(light, 'mf-ceiling-80').getAttribute('aria-checked')) === 'true' && (await tid(light, 'mf-ceiling-75').getAttribute('aria-checked')) === 'false');
	await shot(light, 'setup_levels_changed', 'light');
	await tid(light, 'mf-turn-widened_dips').click();
	await tid(light, 'mf-why-widened_dips').fill('On for this climb');
	await tid(light, 'mf-confirm-widened_dips').click();
	await until(light, 'the protection on', async (p) => (await attr(p, 'mf-protection-widened_dips', 'data-on')) === 'true', 10_000);

	// ---- the climb ----
	await tid(light, 'proceed-to-run').click();
	await until(light, 'the run screen', (p) => tid(p, 'mf-run').isVisible());
	await until(light, 'Start offered', async (p) => (await tid(p, 'act-start').isEnabled()), 10_000);
	await tid(light, 'act-start').click();
	await until(light, 'the first survey playing', async (p) => (await attr(p, 'mf-run', 'data-part')) === 'opening_survey_1', 60_000, 50);
	check('a survey is shown as playing', /Playing/.test(await text(light, 'mf-playing')), await text(light, 'mf-playing'));
	check('Stop is in reach wherever the climb is scrolled to', await stopInReach(light));
	await until(dark, 'the watching screen on the live run', async (p) => (await state(p)) === 'running');
	check('a screen that only watches is offered Stop too', (await attr(dark, 'act-stop', 'aria-disabled')) !== 'true' && (await attr(dark, 'session-role', 'data-role')) === 'observer');
	await both('climb_survey');
	const nowPlays = (p, bursts) => until(p, 'a burst playing with its running response', async () => (await steps(p)).length >= bursts && (await attr(p, 'mf-now', 'data-what')) === 'burst' && Number(await attr(p, 'mf-now', 'data-frames')) >= 2, 120_000, 40);
	await nowPlays(light, 1);
	const line = await text(light, 'mf-now-line');
	check('the burst playing says its level, stage and frame', /^Burst 2\. Playing .*: stage \d of \d, (frame \d+ of \d+|settling)\.$/.test(line), line);
	check('how near a limit it is now is said', /dB (under|over) at \d+ Hz/.test(await text(light, 'mf-now-worst')), await text(light, 'mf-now-worst'));
	check('the reading nearest to a cut is told apart from it', /Nearest to a cut while it played: .* averaged over \d+ frames? so far\./.test(await text(light, 'mf-now-nearest')), await text(light, 'mf-now-nearest'));
	check('its prediction is beside it, each drive as a share of its ceiling', /Shaker.*%/.test(await text(light, 'mf-predicted')), await text(light, 'mf-predicted'));
	const ahead = (p, now) => p.locator(`[data-testid="mf-ahead-row"][data-now="${now}"]`).count();
	check('every level has its prediction once the opening surveys are measured, against the drive ceiling and the shaker', Number(await attr(light, 'mf-ahead', 'data-levels')) === 3 && (await ahead(light, 'to_come')) >= 1 && /velocity/.test(await text(light, 'mf-ahead')) && /%/.test(await text(light, 'mf-ahead')), await text(light, 'mf-ahead'));
	check('where the drive is lowered is drawn hatched, and named', (await light.locator('[data-testid="mf-notches"] [data-by] rect').first().evaluate((e) => getComputedStyle(e).fill)).startsWith('url(') && /Widened Dip/.test(await text(light, 'mf-notch-key')) && /Hz/.test(await text(light, 'mf-notch-list')), await text(light, 'mf-notch-list'));
	await both('predicted', (p) => tid(p, 'mf-ahead').scrollIntoViewIfNeeded());
	check('the bursts to come are listed', (await light.locator('[data-testid="mf-upcoming"]').count()) >= 1, await text(light, 'mf-steps'));
	const liveStep = await tid(light, 'mf-playing').innerText();
	check('the step that plays keeps its number and its level', /^\d+\. -?[\d.]+ dB/.test(liveStep), liveStep);
	await both('climb_live', async (p) => {
		await nowPlays(p, 1);
		await drawn(p, 'mf-live-plot');
	});
	const before = await text(light, 'run-elapsed');
	await until(light, 'the run clock moving on', async (p) => (await text(p, 'run-elapsed')) !== before, 5_000);
	check('the run clock has elapsed, driven and still to drive', /\d/.test(await text(light, 'run-driven')) && /\d/.test(await text(light, 'run-left')), `${await text(light, 'run-elapsed')}; ${await text(light, 'run-driven')}; ${await text(light, 'run-left')}`);
	await until(light, 'the end', async (p) => (await state(p)) === 'finished', 180_000);
	const verdicts = await steps(light);
	check('every burst has a verdict, none abrupt', verdicts.length >= 3 && verdicts.every((v) => ['as_predicted', 'level_dependent'].includes(v)), verdicts.join(', '));
	check('the run ends at its ceiling', (await attr(light, 'mf-end', 'data-outcome')) === 'completed', await text(light, 'mf-end'));
	const folder = await text(light, 'mf-model-folder');
	const hash = await text(light, 'mf-model-hash');
	check('the hash shown is the stored model\'s', JSON.parse(fs.readFileSync(path.join(folder, 'model.json'), 'utf-8')).content_hash === hash, hash.slice(0, 20));
	await until(light, 'the responses at every level', async (p) => Number(await attr(p, 'mf-frf', 'data-levels')) === verdicts.length + 1, 30_000);
	check('the exposure is within its budget', /of 1 min|of 60/.test(await text(light, 'mf-exposure')), await text(light, 'mf-exposure'));
	check('the time driven reads the same in the header and beside the article', (await text(light, 'run-driven')) === (await text(light, 'mf-driven')), `${await text(light, 'run-driven')} and ${await text(light, 'mf-driven')}`);
	check('nothing on the page scrolls the shell', await fits(light));
	await both('end', (p) => tid(p, 'mf-run').locator('.scroll').evaluate((e) => e.scrollTo(0, 0)));
	check('a completed run says what to do next', /What to do next/.test(await text(light, 'mf-end-next')), await text(light, 'mf-end-next'));
	const scroller = tid(light, 'mf-run').locator('.scroll');
	await scroller.evaluate((e) => e.scrollTo(0, 0));
	await light.locator('[data-testid="mf-run"] canvas').first().scrollIntoViewIfNeeded();
	const plotBox = await light.locator('[data-testid="mf-run"] canvas').first().boundingBox();
	await light.mouse.move(plotBox.x + plotBox.width / 2, plotBox.y + plotBox.height / 2);
	const wasAt = await scroller.evaluate((e) => e.scrollTop);
	await light.mouse.wheel(0, 200);
	await light.waitForTimeout(400);
	check('the wheel over a plot scrolls the page', (await scroller.evaluate((e) => e.scrollTop)) > wasAt + 50);
	await scroller.evaluate((e) => e.scrollTo(0, 0));
	await both('surveys', async (p) => {
		await tid(p, 'mf-frf-surveys').click();
		await until(p, 'the three surveys', async () => Number(await attr(p, 'mf-frf', 'data-surveys')) === 3, 20_000);
		await tid(p, 'mf-frf').scrollIntoViewIfNeeded();
	});
	await both('pairs', async (p) => {
		await tid(p, 'mf-frf-pairs').click();
		await until(p, 'every pair drawn', async () => (await p.locator('[data-testid="mf-pair"]').count()) === 2 && Number(await attr(p, 'mf-pairs', 'data-levels')) === 2, 20_000);
		await tid(p, 'mf-pairs-all').click();
		await until(p, 'every level of every pair', async () => Number(await attr(p, 'mf-pairs', 'data-levels')) === verdicts.length + 1, 20_000);
		await tid(p, 'mf-pairs').scrollIntoViewIfNeeded();
	});
	check('every pair names its gauge and its drive, and each level has a line style', /Cover/.test(await text(light, 'mf-pairs')) && /From 3, Shaker/.test(await text(light, 'mf-pairs')) && (await light.locator('[data-testid="mf-pairs-key"] path').evaluateAll((els) => new Set(els.map((e) => e.getAttribute('stroke-dasharray'))).size)) === verdicts.length + 1, await text(light, 'mf-pairs-key'));
	await light.locator('[data-testid="mf-pair"]').nth(1).click();
	await until(light, 'the pair full size', async (p) => (await tid(p, 'mf-gauge').inputValue()) === '2' && (await tid(p, 'mf-frf').isVisible()), 20_000);
	check('choosing a pair opens it full size', true, `gauge ${await tid(light, 'mf-gauge').inputValue()}`);
	check('every level says it was played', (await ahead(light, 'played')) === 3 && (await ahead(light, 'to_come')) === 0);
	for (const p of [light, dark]) await tid(p, 'mf-frf-levels').click();
	await both('end_plots', async (p) => {
		await drawn(p, 'mf-burst-plot');
		await tid(p, 'mf-burst').scrollIntoViewIfNeeded();
		await p.locator('.climb .scroll').evaluate((e) => (e.scrollTop += 380));
	});

	// ---- the model on its page ----
	for (const [p, theme] of [[light, 'light'], [dark, 'dark']]) {
		await tid(p, 'mf-open-model').click();
		await until(p, 'the model on its page', () => p.locator('[data-testid="model-page"]').first().isVisible(), 60_000);
		check(`the stored model opens on its own page (${theme})`, (await text(p, 'model-hash')) === hash);
		await p.waitForTimeout(1500);
		await shot(p, 'model_page', theme);
	}
	await tid(light, 'model-report').click();
	await until(light, 'the report of the model', () => light.getByRole('heading', { name: 'Article Model Report' }).isVisible(), 60_000);
	await light.waitForTimeout(1500);
	await shot(light, 'model_report', 'light');
	const saved = path.join(DATA_ROOT, 'model_report.html');
	await tid(light, 'report-save').click();
	await light.getByPlaceholder('/path/to/report.html').fill(saved);
	await light.getByRole('button', { name: 'Save', exact: true }).last().click();
	await until(light, 'the saved page', () => fs.existsSync(saved) && fs.statSync(saved).size > 100_000, 30_000);
	check('the model has a report of its own, saved as a page', fs.readFileSync(saved, 'utf8').includes('Article Model Report'));
	await tid(light, 'report-print').click();
	await light.locator('[data-testid="report-print-frame"]').waitFor({ state: 'attached', timeout: 30_000 });
	check('and is sent to the print dialog', true);

	// ---- the ceiling a person typed, lowered in the climb ----
	await light.close();
	await dark.close();
	await station(servicePort, structure('Bracket', 0.02, 8e-6), 4);
	light = await openScreen(contexts.light, url('light'), true);
	await ready(light);
	await tid(light, 'proceed-to-run').click();
	// the same setup as the last run's, so the service still holds it: Proceed to Run opens a new run from it
	await until(light, 'a new run', async (p) => (await state(p)) === 'configured', 30_000);
	await light.close();
	// The simulator needs none typed, so the screen asks for none before the climb.
	const typing = await seat(servicePort);
	await typing.call('model_finder.set_ceiling', { ceiling_percent: 75, reason: 'The ceiling for this article', operator: 'A. Person' });
	await typing.leave();
	light = await openScreen(contexts.light, url('light'), true);
	dark = await openScreen(contexts.dark, url('dark'), false);
	await ready(light);
	await tid(light, 'proceed-to-run').click();
	await until(light, 'Start offered', async (p) => tid(p, 'act-start').isEnabled(), 10_000);
	check('before the start the run screen does not offer to lower the ceiling', !(await tid(light, 'mf-lower').isVisible()));
	await tid(light, 'act-start').click();
	await nowPlays(light, 0);
	check('a screen that only watches cannot lower the ceiling', (await attr(dark, 'mf-lower', 'aria-disabled')) !== 'false');
	await tid(light, 'mf-lower').click();
	await tid(light, 'mf-lower-percent').fill('80');
	check('a ceiling over the one in force cannot be typed', (await tid(light, 'mf-lower-confirm').isDisabled()) && /under 75%/.test(await text(light, 'mf-lower-wait')), await text(light, 'mf-lower-wait'));
	await tid(light, 'mf-lower-percent').fill('40');
	await tid(light, 'mf-lower-name').fill('A. Person');
	check('lowering it waits for a reason', await tid(light, 'mf-lower-confirm').isDisabled());
	await shot(light, 'climb_lower_ceiling', 'light');
	await tid(light, 'mf-lower-why').fill('A new noise from the mount');
	await tid(light, 'mf-lower-confirm').click();
	await until(light, 'the ceiling lowered', (p) => tid(p, 'mf-lowered').isVisible(), 10_000);
	check('a lowered ceiling says to what, by whom and why', /Lowered to 40% by A\. Person.*new noise/.test(await text(light, 'mf-lowered')), await text(light, 'mf-lowered'));
	await until(dark, 'the watching screen told of it', (p) => tid(p, 'mf-lowered').isVisible(), 10_000);
	await both('climb_ceiling_lowered', (p) => tid(p, 'mf-lowered').scrollIntoViewIfNeeded());
	await until(light, 'the end', async (p) => (await state(p)) === 'finished', 180_000);
	check('the climb ends at the lowered ceiling and says so', (await attr(light, 'mf-end', 'data-outcome')) === 'climb_ended' && /lowered the ceiling/.test(await text(light, 'mf-end')), await text(light, 'mf-end'));

	// ---- 2: an abrupt step ----------------------------------------------------------------------------
	await light.close();
	await dark.close();
	await station(servicePort, structure('Bracket-moves', 0.35, 1e-6), 4);
	light = await openScreen(contexts.light, url('light'), true);
	dark = await openScreen(contexts.dark, url('dark'), false);
	await ready(light);
	await tid(light, 'proceed-to-run').click();
	// the same setup as the last run's, so the service still holds it: Proceed to Run opens a new run from it
	await until(light, 'Start offered', async (p) => (await state(p)) === 'configured' && (await tid(p, 'act-start').isEnabled()), 30_000);
	await tid(light, 'act-start').click();
	await until(light, 'the hold', async (p) => (await state(p)) === 'held', 180_000);
	check('an abrupt step holds the run, and says what changed', (await attr(light, 'mf-hold', 'data-what')) === 'abrupt' && (await steps(light)).at(-1) === 'abrupt', await text(light, 'mf-hold'));
	check('going on waits for a name', (await attr(light, 'mf-release-continue', 'aria-disabled')) === 'true' && /your name/.test(await text(light, 'mf-hold-wait')), await text(light, 'mf-hold-wait'));
	await tid(light, 'mf-hold-name').fill('R. Example');
	check('and then for a reason', (await attr(light, 'mf-release-continue', 'aria-disabled')) === 'true' && /Say why/.test(await text(light, 'mf-hold-wait')), await text(light, 'mf-hold-wait'));
	check('Stop is in reach while the run is held', await stopInReach(light));
	check('the watching screen shows the hold and may not release it', (await tid(dark, 'mf-hold').isVisible()) && (await attr(dark, 'mf-release-continue', 'aria-disabled')) === 'true');
	await both('hold', (p) => drawn(p, 'mf-burst-plot'));
	const waited = await text(light, 'run-elapsed');
	await until(light, 'the clock counting through the hold', async (p) => (await text(p, 'run-elapsed')) !== waited, 5_000);
	check('the clock counts on through a hold', true, `${waited} to ${await text(light, 'run-elapsed')}`);
	const held = (await steps(light)).length;
	await tid(light, 'mf-hold-name').fill('R. Example');
	await tid(light, 'mf-hold-why').fill('The mount was checked and is sound');
	await tid(light, 'mf-release-continue').click();
	await until(light, 'the run going on', async (p) => (await state(p)) !== 'held' || (await steps(p)).length > held, 20_000, 50);
	check('released, the run goes on', ['running', 'finished', 'held'].includes(await state(light)), await state(light));
	const log = async (p) => (await p.locator('[data-testid="mf-log"]').first().textContent()) ?? '';
	await until(light, 'the reason in the log', async (p) => (await log(p)).includes('The mount was checked and is sound'), 10_000);
	check('the reason is in the log, with the name typed and the seat', /R\. Example at /.test(await log(light)));
	await until(light, 'the end', async (p) => (await state(p)) === 'finished', 180_000);
	check('the end is said, and the model of what was measured is stored', (await attr(light, 'mf-end', 'data-outcome')) === 'completed' && (await tid(light, 'mf-model').isVisible()), await text(light, 'mf-end'));
	check('a run let past an abrupt step is no plain Completed, on its card and in the header', /After 1 Hold Was Released/.test(await text(light, 'mf-end')) && /Hold Released/.test(await text(light, 'run-state')), await text(light, 'run-state'));
	const tried = await light.locator('[data-testid^="mf-step-"]').evaluateAll((els) => els.map((e) => e.dataset.outcome));
	check('the burst cut at the abrupt step says it was cut, and why', tried.includes('cut') && /Cut/.test(await text(light, 'mf-steps')), await text(light, 'mf-steps'));
	await both('end_after_hold', (p) => tid(p, 'mf-steps').scrollIntoViewIfNeeded());
	await tid(light, 'act-reset').click();
	await until(light, 'Start offered', async (p) => (await state(p)) === 'configured' && (await tid(p, 'act-start').isEnabled()), 30_000);
	await tid(light, 'act-start').click();
	await until(light, 'the hold again', async (p) => (await state(p)) === 'held', 180_000);
	await tid(dark, 'act-stop').click();
	await until(light, 'the stop', async (p) => (await state(p)) === 'finished', 60_000);
	check('the watching screen stops a held run', (await attr(light, 'mf-end', 'data-outcome')) === 'operator_stop', await text(light, 'mf-end'));
	check('stopped at a hold, the end says that the hold stays open', /The hold stays open on these channels/.test(await text(light, 'mf-end')), await text(light, 'mf-end'));
	await both('end_stopped');

	// ---- 3: a step that cannot be judged, and a named end ----------------------------------------------
	await light.close();
	await dark.close();
	const small = 4e-8;
	const draftOf = (over) => ({ ...DRAFT, identity: { design: 'Bracket', part_number: 'B-1', serial: 'SN 0007' }, ...over });
	const reopen = async (draft) => {
		for (const theme of ['light', 'dark']) {
			const p = await openScreen(contexts[theme], url(theme), theme === 'light');
			await p.evaluate(([key, d]) => localStorage.setItem(key, JSON.stringify(d)), [KEY, draft]);
			await p.close();
		}
		light = await openScreen(contexts.light, url('light'), true);
		dark = await openScreen(contexts.dark, url('dark'), false);
		await ready(light);
		await tid(light, 'act-apply').click();
		await until(light, 'the setup applied', async (p) => (await attr(p, 'run-state', 'data-state')) === 'configured', 30_000);
		await tid(light, 'proceed-to-run').click();
		await until(light, 'Start offered', async (p) => (await state(p)) === 'configured' && (await tid(p, 'act-start').isEnabled()), 30_000);
		await tid(light, 'act-start').click();
	};
	await station(servicePort, structure('Small-bracket', 0, 0, Math.sqrt(small / 0.001)), 8);
	await reopen(draftOf({ limits: { 2: small * 50 }, tests: [{ ...DRAFT.tests[1], tables: flat(small) }], levels: { ...DRAFT.levels, ladder_db: [-36, -12, -6, 0], burst_frames: 8 } }));
	// the run before was stopped at its hold, which nobody has acknowledged: this one drives nothing until somebody does
	await until(light, 'the earlier hold', async (p) => (await state(p)) === 'held', 60_000);
	check('a hold left open is met by the next run before it drives, and only Continue is offered', (await attr(light, 'mf-hold', 'data-what')) === 'earlier_hold' && (await steps(light)).every((v) => !v) && (await light.locator('[data-testid^="mf-release-"]').count()) === 1 && /An Earlier Hold Was Not Acknowledged/.test(await text(light, 'mf-hold')), await text(light, 'mf-hold'));
	await both('hold_earlier');
	await tid(light, 'mf-hold-name').fill('R. Example');
	await tid(light, 'mf-hold-why').fill('The earlier article was taken off');
	await tid(light, 'mf-release-continue').click();
	await until(light, 'the first hold', async (p) => (await state(p)) === 'held' && (await attr(p, 'mf-hold', 'data-what')) !== 'earlier_hold', 120_000);
	if ((await attr(light, 'mf-hold', 'data-what')) !== 'not_judged') {
		// the lowest level is in the noise, which reads as a change; the step after it is the one looked at
		await tid(light, 'mf-hold-name').fill('R. Example');
		await tid(light, 'mf-hold-why').fill('The lowest level is in the noise');
		await tid(light, 'mf-release-continue').click();
		await until(light, 'the next hold', async (p) => (await state(p)) === 'held' && (await attr(p, 'mf-hold', 'data-what')) === 'not_judged', 120_000);
	}
	check('a step that cannot be judged holds the run and says why', /Could Not Be Judged/.test(await text(light, 'mf-hold')) && /scatter/.test(await text(light, 'mf-hold-reasons')) && (await steps(light)).at(-1) === 'not_judged', await text(light, 'mf-hold'));
	check('only the two words the service lists are offered', (await light.locator('[data-testid^="mf-release-"]').count()) === 2);
	await both('hold_not_judged');
	await tid(light, 'mf-hold-name').fill('R. Example');
	await tid(light, 'mf-hold-why').fill('The gauge noise is looked at first');
	await tid(light, 'mf-release-end_climb').click();
	await until(light, 'the end', async (p) => (await state(p)) === 'finished', 120_000);
	check('ended at the hold, the run says so and stores what was measured', (await attr(light, 'mf-end', 'data-outcome')) === 'climb_ended' && (await tid(light, 'mf-model').isVisible()), await text(light, 'mf-end'));
	await light.close();
	await dark.close();

	await station(servicePort, structure('Bracket-quiet', 0, 0), 4);
	await reopen(draftOf({ tests: [{ ...DRAFT.tests[1], tables: flat(1e-11) }], title: 'Bracket Model, Quiet Test' }));
	await until(light, 'the named end', async (p) => (await state(p)) === 'finished', 120_000);
	check('a run whose limit is in the noise ends by that name, with what to do', (await attr(light, 'mf-end', 'data-reason')) === 'limit_in_noise' && /Too Near the Noise/.test(await text(light, 'mf-end')) && /noise/.test(await text(light, 'mf-end-next')), await text(light, 'mf-end'));
	check('no model is stored, and the article is still named', (await tid(light, 'mf-no-model').isVisible()) && /Bracket, part B-1/.test(await text(light, 'mf-end-article')), await text(light, 'mf-end-article'));
	const page = (await light.locator('body').innerText()).replace(/\s+/g, ' ');
	check('a run that is over promises nothing more', !/Not yet|once the first survey ends|once a burst ends|has ended yet/.test(page) && /Not measured/.test(await text(light, 'mf-steps')), await text(light, 'mf-steps'));
	await both('end_named');
	await light.close();
	await dark.close();

	// ---- the ends a climb comes to short of its ceiling, and an article slow to come back ----
	const finished = (p) => until(p, 'the end', async () => (await state(p)) === 'finished', 180_000);
	await station(servicePort, structure('Bracket-steady', 0, 0), 8);
	await reopen(draftOf({ title: 'Bracket Model, Small Amplifier', drives: { 3: { ...DRAFT.drives[3], ceiling_vrms: 0.1, peak_v: 1 } } }));
	await finished(light);
	check('a level that needs more drive than its ceiling ends the climb by that name, with what to do', (await attr(light, 'mf-end', 'data-reason')) === 'drive_ceiling' && /Needs More Drive Than Its Ceiling/.test(await text(light, 'mf-end')) && /amplifier/.test(await text(light, 'mf-end-next')), await text(light, 'mf-end'));
	check('the refused level says so beside its prediction, and that it was not played', /Would not be played/.test(await text(light, 'mf-ahead-refused')) && (await ahead(light, 'not_played')) === 1 && (await ahead(light, 'played')) === 2, await text(light, 'mf-ahead-refused'));
	await both('end_drive_ceiling');
	await both('refused_level', (p) => tid(p, 'mf-ahead').scrollIntoViewIfNeeded());
	await light.close();
	await dark.close();
	await station(servicePort, structure('Bracket-steady', 0, 0), 8);
	await reopen(draftOf({ title: 'Bracket Model, Small Budget', levels: { ...DRAFT.levels, exposure_budget_s: 4 } }));
	await finished(light);
	check('a climb that spends its budget ends by that name, with what to do', (await attr(light, 'mf-end', 'data-reason')) === 'exposure_budget' && /raise the budget/.test(await text(light, 'mf-end-next')), await text(light, 'mf-end'));
	await both('end_budget');
	await light.close();
	await dark.close();
	await station(servicePort, structure('Bracket-slow', 0.2, 1e-7), 8);
	await reopen(draftOf({ title: 'Bracket Model, Slow to Recover' }));
	for (;;) {
		await until(light, 'a hold or the end', async (p) => ['held', 'finished'].includes(await state(p)), 400_000);
		if ((await state(light)) === 'finished') break;
		await tid(light, 'mf-hold-name').fill('R. Example');
		await tid(light, 'mf-hold-why').fill('The article is known to soften');
		await tid(light, 'mf-release-continue').click();
		await until(light, 'the run going on', async (p) => (await state(p)) !== 'held', 20_000, 25);
	}
	check('an article not back within the time allowed is told apart from a changed one, and it is no alarm', (await attr(light, 'mf-closing', 'data-verdict')) === 'coming_back' && (await light.locator('[data-testid="mf-closing"] [data-mark]').getAttribute('data-mark')) === 'returning' && /Not Back Within the Time Allowed.*Let it rest and survey it again/.test(await text(light, 'mf-closing')), await text(light, 'mf-closing'));
	await both('end_coming_back');

	// ---- 4: what only a fault shows -------------------------------------------------------------------
	await light.close();
	await dark.close();
	const faultVar = 'HERTZFORGE_SIM_FAULT_FILE';
	check('a service as released has no way to be given a fault', !fs.readFileSync(exe).includes(faultVar) && fs.readFileSync(debugExe).includes(faultVar));
	const faultFile = path.join(DATA_ROOT, 'fault.json');
	/** The gauge on input `input`, counted from zero, reads `gain` of what it should from now on. */
	const fault = (input, gain) => {
		fs.writeFileSync(`${faultFile}.new`, JSON.stringify({ input, gain }));
		fs.renameSync(`${faultFile}.new`, faultFile);
	};
	const sound = () => fs.rmSync(faultFile, { force: true });
	controlPort = await freePort();
	const faulty = start('sds-control (debug)', debugExe, ['--simulate', '--port', String(controlPort)], { env: { ...ENV, [faultVar]: faultFile } });
	await waitFor('the debug control service', () => faulty.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
	const article = structure('Bracket-steady', 0, 0);
	const faultRun = async (title, over = {}) => {
		await station(controlPort, article, 4);
		await reopen(draftOf({ title, ...over }));
	};
	const inClosing = (p) => until(p, 'the closing survey', async () => (await attr(p, 'mf-run', 'data-part')) === 'closing_survey', 180_000, 25);
	const shut = async () => {
		await light.close();
		await dark.close();
		sound();
	};
	const toClosing = (p) => tid(p, 'mf-closing').scrollIntoViewIfNeeded();

	await faultRun('Bracket Model, Stopped in the Closing Survey');
	await inClosing(light);
	// The part is told before its first frame is played: stop it once it has driven.
	const drivenThen = await text(light, 'run-driven');
	await until(light, 'the closing survey driving', async () => (await text(light, 'run-driven')) !== drivenThen, 60_000, 25);
	await tid(light, 'act-stop').click();
	await finished(light);
	check('a run stopped in its closing survey says the survey was started and stopped, not that it was not played', (await attr(light, 'mf-end-left-out', 'data-part')) === 'closing_survey' && /started and stopped before it was finished/.test(await text(light, 'mf-end')) && !/was not played/.test(await text(light, 'mf-end')) && !/Completed/.test(await text(light, 'mf-end')), await text(light, 'mf-end'));
	await both('end_stopped_in_closing');
	await shut();

	await faultRun('Bracket Model, Different at the End');
	await inClosing(light);
	fault(1, 1.5);
	await finished(light);
	check('an article different at the end says what was measured and that a later survey will show whether it recovers', (await attr(light, 'mf-closing', 'data-verdict')) === 'different' && (await attr(light, 'run-state', 'data-mark')) === 'triangle' && /Completed, Different at the End/.test(await text(light, 'mf-end')) && /survey it again/.test(await text(light, 'mf-end-next')) && /Different at the End of the Run/.test(await text(light, 'mf-closing')) && /closing surveys ran .*did not see it coming back/.test(await text(light, 'mf-closing')) && /low-level survey later will show/i.test(await text(light, 'mf-closing')), await text(light, 'mf-closing'));
	check('Survey Again says what it plays and its exposure before it plays', /\d.*%?.*(s|min)/.test(await text(light, 'mf-again')) && /exposure|ceiling/.test(await text(light, 'mf-again')) && /drives come on/.test(await text(light, 'mf-again')), await text(light, 'mf-again'));
	check('a screen that only watches may not survey again', (await tid(dark, 'mf-survey-again').count()) === 0 || (await attr(dark, 'mf-survey-again', 'aria-disabled')) === 'true');
	await both('end_different', toClosing);
	const again = async (count) => {
		await tid(light, 'mf-again-name').fill('R. Example');
		await tid(light, 'mf-survey-again').click();
		await until(light, 'the survey playing', async (p) => (await state(p)) === 'running', 60_000, 25);
		if (count) await until(light, 'the later reading', async (p) => (await state(p)) === 'finished' && Number(await attr(p, 'mf-closing', 'data-again')) === count, 120_000);
	};
	await again(0);
	check('while it plays the page says so, with Stop and Abort in reach', (await tid(light, 'mf-again-now').isVisible()) && (await stopInReach(light)) && (await tid(light, 'act-abort').isEnabled()) && (await attr(dark, 'act-stop', 'aria-disabled')) !== 'true', await text(light, 'mf-playing'));
	await both('survey_again_live', (p) => p.locator('.climb .scroll').evaluate((e) => (e.scrollTop = 0)));
	await tid(light, 'act-stop').click();
	await until(light, 'the stopped survey', async (p) => (await state(p)) === 'finished' && Number(await attr(p, 'mf-closing', 'data-again')) === 1, 60_000);
	const readings = (p) => p.locator('[data-testid="mf-closing-again"]').evaluateAll((els) => els.map((e) => e.textContent.replace(/\s+/g, ' ').trim()));
	check('a survey that was stopped is Not Measured, and the run keeps its own end', /Not Measured/.test((await readings(light))[0]) && (await attr(light, 'mf-end', 'data-outcome')) === 'completed', (await readings(light))[0]);
	await again(2);
	check('still different, it says after how long, beside the reading at the end', /Still Different After \d+ min/.test((await readings(light))[1]) && /Different at the End of the Run/.test(await text(light, 'mf-closing-first')), (await readings(light))[1]);
	await both('still_different', toClosing);
	await tid(light, 'mf-open-model').click();
	await until(light, 'the model on its page', (p) => tid(p, 'model-page').isVisible(), 60_000);
	// the run is in the project beside its model, so what is counted is that nothing is added
	const listed = await light.locator('[data-testid^="object-"]').count();
	check('the model\'s page has the reading it was stored with and both later surveys', (await attr(light, 'model-closing', 'data-state')) === 'different' && (await light.locator('[data-testid="model-again"]').count()) === 2, await text(light, 'model-climb'));
	await light.evaluate(() => (location.hash = '#acquire'));
	await until(light, 'the run again', (p) => tid(p, 'mf-closing').isVisible(), 30_000);
	sound();
	await again(3);
	check('found back, it says so, and the first reading stays', (await attr(light, 'mf-closing', 'data-verdict')) === 'came_back' && /Came Back After \d+ min/.test((await readings(light))[2]) && (await attr(light, 'mf-closing-first', 'data-verdict')) === 'different', (await readings(light))[2]);
	check('there is nothing left to survey, and it is not offered', !(await tid(light, 'mf-survey-again').isVisible()));
	await both('came_back', toClosing);
	const page2 = async (p) => {
		await tid(p, 'mf-open-model').click();
		await until(p, 'the model with its last survey', async () => (await p.locator('[data-testid="model-again"]').count()) === 3, 60_000);
		await tid(p, 'model-climb').scrollIntoViewIfNeeded();
	};
	await both('model_page_again', page2);
	check('opened again, the model is given the survey and not added twice', (await light.locator('[data-testid^="object-"]').count()) === listed && /Came Back After/.test(await text(light, 'model-climb')), await text(light, 'model-climb'));
	await tid(light, 'model-report').click();
	await until(light, 'the report of the model', () => light.getByRole('heading', { name: 'Article Model Report' }).isVisible(), 60_000);
	await until(light, 'the closing reading and the later surveys in the report', async (p) => {
		const said = await Promise.all(p.frames().map((f) => f.locator('body').innerText().catch(() => '')));
		return said.some((t) => /At the end of the run: ✕ Different at the End/.test(t) && /✓ Came Back After/.test(t));
	}, 30_000);
	check('the report has the closing reading and each later survey', true);
	await shot(light, 'report_again', 'light');
	await light.evaluate(() => (location.hash = '#signals'));
	await until(light, 'the project tree', (p) => p.locator('[data-testid^="object-"]').first().isVisible(), 30_000);
	const objects = await light.locator('[data-testid^="object-"]').allTextContents();
	await light.reload();
	await until(light, 'the project after the reload', async (p) => objects.length > 0 && (await p.locator('[data-testid^="object-"]').count()) === objects.length, 30_000);
	check('the project is still open after the page is reloaded', true, `${objects.length} objects`);
	await shot(light, 'reloaded', 'light');
	await shut();
	const nothing = await station(controlPort, article, 4, ROWS, 'model_finder.survey_again', { operator: 'Bench Script' });
	check('the service refuses a survey there is no use for', /^model_finder.survey_again nothing_to_survey: There is nothing to survey again/.test(nothing), nothing);

	await faultRun('Bracket Model, a Gauge Off');
	await inClosing(light);
	fault(1, 0.1);
	await finished(light);
	check('a gauge that fell quiet in the closing survey is set aside and named', /A Gauge Was Set Aside/.test(await text(light, 'mf-set-aside')) && /Cover/.test(await text(light, 'mf-set-aside')) && (await attr(light, 'mf-closing', 'data-verdict')) === 'not_judged_setup', await text(light, 'mf-closing'));
	await both('gauge_set_aside', toClosing);
	await shut();

	fault(1, 0);
	await faultRun('Bracket Model, a Dead Limit Gauge');
	await finished(light);
	check('a limit gauge that reads nothing ends the run before the climb and is named', (await attr(light, 'mf-end', 'data-reason')) === 'limit_gauge' && /Cover|[Gg]auge 2/.test(await text(light, 'mf-end')) && (await steps(light)).every((v) => !v), await text(light, 'mf-end'));
	await both('limit_gauge_dead');
	await shut();

	await faultRun('Bracket Model, a Limit Gauge Falls');
	await until(light, 'the first burst', async (p) => (await attr(p, 'mf-now', 'data-what')) === 'burst', 120_000, 25);
	fault(1, 0.1);
	await until(light, 'the hold', async (p) => ['held', 'finished'].includes(await state(p)), 120_000);
	check('a limit gauge that falls in the climb holds the run and is named', (await attr(light, 'mf-hold', 'data-what')) === 'limit_gauge' && /Cover|[Gg]auge 2/.test(await text(light, 'mf-hold')), await text(light, 'mf-hold'));
	await both('hold_limit_gauge');
	await tid(light, 'mf-hold-name').fill('R. Example');
	await tid(light, 'mf-hold-why').fill('The gauge came off');
	await tid(light, 'mf-release-end_climb').click();
	await finished(light);
	check('released, the climb is over, and the end says which gauge', /read far too low there/.test(await text(light, 'mf-end-depends')) && (await attr(light, 'mf-end', 'data-reason')) === 'limit_gauge' && (await tid(light, 'mf-model').isVisible()), await text(light, 'mf-end'));
	await both('end_limit_gauge');
	await shut();

	const controlFalls = async () => {
		await until(light, 'the first burst', async (p) => (await attr(p, 'mf-now', 'data-what')) === 'burst', 120_000, 25);
		fault(0, 0.1);
		await until(light, 'the hold', async (p) => ['held', 'finished'].includes(await state(p)), 120_000);
	};
	await faultRun('Bracket Model, a Control Gauge Falls');
	await controlFalls();
	check('a control gauge that falls in the climb holds the run, is named, and is suspected and not the article', (await attr(light, 'mf-hold', 'data-what')) === 'control_gauge' && /Control gauge 1 read \d+ dB under/.test(await text(light, 'mf-hold-reasons')) && /its cable or its mounting, not the article/.test(await text(light, 'mf-hold-gauge')), await text(light, 'mf-hold'));
	await both('hold_control_gauge');
	await tid(light, 'act-stop').click();
	await finished(light);
	check('stopped at the hold, the end says it stays open and what that stops', (await attr(light, 'mf-end-hold', 'data-what')) === 'control_gauge' && (await attr(light, 'mf-end-hold', 'data-recorded')) === 'true' && /holds until a person acknowledges it/.test(await text(light, 'mf-end-hold')), await text(light, 'mf-end-hold'));
	await both('end_hold_open');
	await shut();
	await faultRun('Bracket Model, After a Control Gauge Fell');
	await until(light, 'the earlier hold', async (p) => (await state(p)) === 'held', 60_000);
	check('the next run holds for it before it drives', (await attr(light, 'mf-hold', 'data-what')) === 'earlier_hold' && /[Cc]ontrol gauge/.test(await text(light, 'mf-hold')), await text(light, 'mf-hold'));
	await tid(light, 'mf-hold-name').fill('R. Example');
	await tid(light, 'mf-hold-why').fill('The gauge was put back');
	await tid(light, 'mf-release-continue').click();
	await controlFalls();
	await tid(light, 'mf-hold-name').fill('R. Example');
	await tid(light, 'mf-hold-why').fill('It came off again');
	await tid(light, 'mf-release-continue').click();
	await finished(light);
	check('released, the climb ended by that name, and the gauge is set aside', (await attr(light, 'mf-end', 'data-reason')) === 'control_gauge' && /A Control Gauge Read Far Too Low/.test(await text(light, 'mf-end')) && /Control gauge 1/.test(await text(light, 'mf-end')) && (await tid(light, 'mf-set-aside').isVisible()) && !(await tid(light, 'mf-end-hold').isVisible()), await text(light, 'mf-end'));
	await both('end_control_gauge');
	breakRegister();
	await tid(light, 'mf-again-name').fill('R. Example');
	await tid(light, 'mf-survey-again').click();
	await until(light, 'the refusal', (p) => tid(p, 'refusal').isVisible(), 30_000);
	check('while the register of holds cannot be written a survey is refused, and the screen says what to do', (await attr(light, 'refusal', 'data-reason')) === 'model_hold_not_recorded' && /The Register of Holds Cannot Be Written/.test(await text(light, 'refusal')) && /has room/.test(await text(light, 'refusal')) && (await state(light)) === 'finished', await text(light, 'refusal'));
	await shot(light, 'register_refused', 'light');
	mendRegister();
	await shut();

	await faultRun('Bracket Model, Its Folder Deleted');
	await until(light, 'the first burst', async (p) => (await attr(p, 'mf-now', 'data-what')) === 'burst', 120_000, 25);
	const runFolder = [...fs.readdirSync(DATA_ROOT, { recursive: true })].map(String).filter((f) => path.basename(f) === 'run.json').map((f) => path.join(DATA_ROOT, path.dirname(f))).sort((a, b) => fs.statSync(b).birthtimeMs - fs.statSync(a).birthtimeMs)[0];
	// Windows moves no folder that has an open file in it: there it is deleted in place until nothing puts a file back
	try {
		fs.renameSync(runFolder, path.join(DATA_ROOT, 'deleted'));
	} catch {
		for (const until = Date.now() + 10_000; fs.existsSync(runFolder) && Date.now() < until; ) {
			try {
				fs.rmSync(runFolder, { recursive: true, force: true });
			} catch {
				await new Promise((r) => setTimeout(r, 5));
			}
		}
		if (fs.existsSync(runFolder)) throw new Error('the folder stays');
	}
	await finished(light);
	check('a run whose folder is deleted ends, says so, and keeps the time driven', (await attr(light, 'mf-end', 'data-reason')) === 'record_incomplete' && (await tid(light, 'mf-no-model').isVisible()) && !(await tid(light, 'act-open-analysis').isVisible()) && !/^0 s/.test(await text(light, 'run-driven')), `${await text(light, 'mf-end')} ${await text(light, 'run-driven')}`);
	await both('record_incomplete');
	await shut();

	// a structure with two gauges on a table that has three
	const wide = [ROWS[0], ROWS[1], { ...row(3, 'monitor', 7, 'X+', 'Far Cover') }, { ...ROWS[2], index: 4 }];
	await station(controlPort, article, 4, wide);
	const setupOn = async (p) => {
		await p.evaluate(([key, d]) => localStorage.setItem(key, JSON.stringify(d)), [KEY, draftOf({ drives: { 4: DRAFT.drives[3] } })]);
		await p.reload();
	};
	light = await openScreen(contexts.light, url('light'), false);
	await setupOn(light);
	await light.close();
	light = await openScreen(contexts.light, url('light'), true);
	await until(light, 'the finding on the structure', async (p) => /structure/i.test(await text(p, 'mf-ready')) || /\d error/.test(await text(p, 'mf-ready')), 60_000);
	const found = (await tid(light, 'model-finder-screen').innerText()).replace(/\s+/g, ' ');
	check('a structure that does not fit its channels is said in words of the article', /structure/i.test(found) && !/\bplant\b(?! file)/i.test(found), await text(light, 'mf-ready'));
	await shot(light, 'structure_unknown', 'light');
	dark = light;
	controlPort = servicePort;

	// ---- 5: a hardware station -------------------------------------------------------------------------
	const reference = { kind: 'inline', freqs_hz: [60, 100, 140], n: 1, re: [0.001, 0.001, 0.001], im: [0, 0, 0] };
	for (const theme of ['light', 'dark']) {
		const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
		await ctx.addInitScript(([key, draft]) => location.protocol !== 'about:' && localStorage.setItem(key, JSON.stringify(draft)), [KEY, { ...DRAFT, drives: {}, limits: {}, identity: { design: 'Bracket' }, tests: [{ name: 'Qualification', source: 'held', same: true, tables: {}, held: { reference, from: 'Copied from the MIMO Random setup.' }, path: '' }] }]);
		const p = await ctx.newPage();
		await p.goto(`http://127.0.0.1:${shellPort}/?mock=1&mock_dt9837=emulator&theme=${theme}#acquire`);
		await until(p, 'the chooser', () => tid(p, 'test-type-chooser').isVisible());
		await tid(p, 'test-type-model_finder').click();
		await tid(p, 'claim').click();
		await until(p, 'control', async () => (await attr(p, 'session-role', 'data-role')) === 'controller');
		await tid(p, 'configure-open').click();
		await tid(p, 'station-dt9837').click();
		await tid(p, 'station-use').click();
		await until(p, 'the station in use', async () => /DT9837/.test(await text(p, 'station-current')), 30_000);
		await tid(p, 'configure-back').click();
		await until(p, 'the screen saying it runs only on the simulator', () => tid(p, 'mf-simulator-only').isVisible(), 30_000);
		check(`on a hardware station the screen says why it does not run (${theme})`, (await attr(p, 'mf-simulator-only', 'data-reason')) === 'simulator_only' && /only on the simulator/.test(await text(p, 'mf-simulator-only')), await text(p, 'mf-simulator-only'));
		await tid(p, 'tab-levels').click();
		await shot(p, 'simulator_only_setup', theme);
		await tid(p, 'proceed-to-run').click();
		await until(p, 'the run screen', () => tid(p, 'mf-run').isVisible(), 30_000);
		check('Start is not offered there, and says why', (await tid(p, 'act-start').isDisabled()) && (await tid(p, 'act-arm').isDisabled()) && /only on the simulator/.test(await text(p, 'run-bar')), await text(p, 'run-bar'));
		await shot(p, 'simulator_only_run', theme);
		await ctx.close();
	}
	check('no page error was raised', errors.length === 0, errors.join('; '));
} catch (e) {
	failed = e;
	console.error(e);
	for (const [k, ctx] of browser.contexts().entries()) {
		const p = ctx.pages().at(-1);
		if (p) await p.screenshot({ path: path.join(SHOTS, `failure_${k}.png`) }).catch(() => {});
	}
	console.error(errors.join('\n'), service.log.slice(-10).join(''));
} finally {
	await browser.close();
	stopAll();
	try {
		fs.rmSync(DATA_ROOT, { recursive: true, force: true, maxRetries: 5 });
	} catch {
		console.error(`not removed: ${DATA_ROOT}`);
	}
}

const big = shots.filter((s) => s.kb > 1024);
console.log(`\n${results.filter((r) => r.ok).length} of ${results.length} checks passed; ${shots.length} screenshots, largest ${Math.max(0, ...shots.map((s) => s.kb))} kB${big.length ? `; over 1 MB: ${big.map((s) => s.file).join(', ')}` : ''}`);
process.exit(failed || big.length ? 1 : 0);
