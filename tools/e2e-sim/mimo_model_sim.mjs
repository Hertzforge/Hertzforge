// MIMO Random started from a stored model, on the simulator, end to end: the real control service
// and the shell, driven through the installed Chrome, every check made on what the screen shows.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/mimo_model_sim.mjs [--shots <dir>] [--headed]
//
// It builds and starts `sds-control` (release, simulations only, loopback, a free port, a data root
// of its own) and the shell's dev server (a free port), and stops both. The simulator plays a
// structure of two gauges and two drives from a plant file, in real time; the whole takes about
// twelve minutes. Not part of `npm test`.
//
// 1. The run identifies unless told otherwise. After it, Store as a Model writes the
//    identification into a new folder and shows its hash.
// 2. The stored model is picked and previewed: how it was made, its hash, no check yet. A model
//    changed in its folder after that is refused by the load. Loaded in Step, the service calls
//    the setup re-mounted, and Start at Level is not offered. With the setup declared untouched it
//    calls it the same, and Start at Level is. The run holds for the check, reads Current, and
//    engages holding the model.
// 3. On the same structure with one resonance moved, the check reads Changed and the run is
//    blocked until a reason is given; it then goes on in Step. While it is blocked no other check
//    can be asked for: the screen says why, and the service refuses it.
// 4. The same without the untouched statement: the setup is re-mounted and the verdict is Compared
//    Only, and the run is blocked all the same, saying why.
// 5. Nobody answered that hold. On the structure as it was, the preview and the load say a hold is
//    open, and the run is blocked after a quiet reading too, until a reason is given.
// 6. With one small resonance more and no untouched statement, the reading is under the upper gate
//    and Compared Only. The screen says it would have read Changed, and the run is blocked.
//    Nobody answers that hold.
// 7. With the ledger damaged, the preview and the load say it cannot be used, and that the hold of
//    step 6 is open all the same. The run is blocked after a quiet reading for both, until a reason
//    is given, which starts a new ledger and keeps the old; the screen says where it was recorded.
// 8. With neither the ledger nor the service's register of holds to be written, a hold is shown as
//    not recorded, going on is refused, and so is the next load. Once the register can be written it
//    keeps the hold by itself, and a reason too, and the screen says that the ledger has neither.
//
// Screenshots (1,440 by 900): `<prefix>_<name>.png` (prefix `model`).

import { chromium } from 'playwright-core';
import { execFileSync, spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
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
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-mimo-model'));
const HEADED = args.includes('--headed');
const PREFIX = flag('--prefix') ?? 'model';
fs.mkdirSync(SHOTS, { recursive: true });
const DATA_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-model-data-'));
const MODEL = path.join(DATA_ROOT, 'bracket-model');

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
	results.push({ name, ok, detail });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
	if (!ok) throw new Error(`check failed: ${name} ${detail}`);
}

const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();
const text = async (page, id) => ((await tid(page, id).textContent()) ?? '').replace(/\s+/g, ' ').trim();
const attr = (page, id, name) => tid(page, id).getAttribute(name);
const until = (page, what, fn, ms) => waitFor(what, () => fn(page), ms);
const shots = [];

async function shot(page, name) {
	const file = path.join(SHOTS, `${PREFIX}_${name}.png`);
	await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
	await page.waitForTimeout(400);
	await page.screenshot({ path: file });
	const kb = Math.round(fs.statSync(file).size / 1024);
	shots.push({ file, kb });
	console.log(`      screenshot ${file} (${kb} kB)`);
}

async function fill(locator, value) {
	await locator.fill(String(value));
	await locator.blur();
}

// ---- the structure, the same with one resonance moved, with one more, and with a louder gauge ------------------------
function structure(name, second, more = [], gain = 1) {
	const mode = (f_hz, drive_shape, output_shape, q = 25) => ({ f_hz, q, drive_shape, output_shape: [gain * output_shape[0], output_shape[1]], response: 'acceleration' });
	const text = JSON.stringify({
		kind: 'modal',
		name,
		outputs: [1, 2].map((n) => ({ dof: `${n}X+`, quantity: 'acceleration', unit: 'g' })),
		drives: [5, 6].map((n) => ({ dof: `${n}Z+`, unit: 'V' })),
		modes: [mode(180, [1, 0.4], [0.8, 0.5]), mode(second, [0.5, -1], [0.7, -0.9]), mode(1100, [0.9, 0.8], [-0.5, 1]), ...more.map((m) => mode(...m))],
		residual: [2 * gain, 0.3 * gain, 0.3, 2],
		noise_rms: 0.0005
	});
	const file = path.join(DATA_ROOT, `${name}.json`);
	fs.writeFileSync(file, text);
	return { path: file, sha256: createHash('sha256').update(text).digest('hex') };
}

const row = (index, role, node, direction) => ({
	index,
	enabled: true,
	description: role === 'drive' ? `Shaker ${index - 2}` : `Control ${index}`,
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
const ROWS = [row(1, 'control', 1, 'X+'), row(2, 'control', 2, 'X+'), row(3, 'drive', 5, 'Z+'), row(4, 'drive', 6, 'Z+')];

/** Put a structure and its channel table on the service from a connection of its own, then let go. */
async function station(port, plant) {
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
				if (v.error) p?.reject(new Error(`${p.method}: ${v.error.message}`));
				else p?.resolve(v.result);
			}
		};
	});
	const call = (method, params = {}) =>
		new Promise((resolve, reject) => {
			pending.set(++id, { resolve, reject, method });
			ws.send(JSON.stringify({ type: 'request', id, method, params }));
		});
	await call('session.claim', { name: 'Station setup' });
	await call('station.select', { kind: 'sim', simulator: { plant } });
	const { revision } = await call('channels.get');
	await call('channels.set', { revision, channels: ROWS });
	await call('session.release');
	ws.close();
}

/** The setup draft the screen opens with: short frames and a short schedule; the rest is usual. */
const DRAFT = {
	title: 'Bracket Random',
	estimation: { fs_hz: 4096, n_pts: 1024, frames_per_loop: 8 },
	identification: { frames: 128, noise_frames: 16 },
	control: { level_ramp_s: 1, shutdown_ramp_s: 1 },
	schedule: { mode: 'auto', levels: [{ db: -12, dwell_s: 5 }, { db: -6, dwell_s: 5 }, { db: 0, dwell_s: 0 }], full_level_s: 90 }
};

/** Open MIMO Random in control of the station. */
async function openScreen(ctx, url) {
	const p = await ctx.newPage();
	await p.goto(url);
	await until(p, 'the chooser', async () => (await attr(p, 'conn-control', 'data-status')) === 'open' && (await tid(p, 'test-type-chooser').isVisible()));
	await tid(p, 'test-type-mimo_random').click();
	await until(p, 'the MIMO Random screen', () => tid(p, 'mimo-screen').isVisible());
	await tid(p, 'claim').click();
	await until(p, 'control', async () => (await attr(p, 'session-role', 'data-role')) === 'controller');
	return p;
}

async function identification(p) {
	if (!(await tid(p, 'tab-identification').isVisible())) await tid(p, 'flow-setup').click();
	await tid(p, 'tab-identification').click();
	await tid(p, 'model-source').scrollIntoViewIfNeeded();
}

const phase = (p) => attr(p, 'mimo-predict', 'data-phase');

/** Load what is entered, and wait for the service's report of it in `mode`. */
async function load(p, mode) {
	await tid(p, 'model-preview-go').click();
	await until(p, 'the preview', async () => (await tid(p, 'model-preview').isVisible()) && (await tid(p, 'model-preview-go').isEnabled()), 30_000);
	await tid(p, `model-mode-${mode.toLowerCase().replaceAll(' ', '_')}`).click();
	await until(p, 'the load to be offered', () => tid(p, 'model-load').isEnabled(), 30_000);
	await tid(p, 'model-load').click();
	await until(p, 'the model loaded', async () => (await tid(p, 'model-report').isVisible()) && (await attr(p, 'model-report', 'data-stale')) === 'false' && (await text(p, 'model-report')).includes(`Mode${mode}`), 30_000);
}

/** Start, which is on the Run card of the Run step. */
async function begin(p) {
	if (!(await tid(p, 'act-start').isVisible())) await tid(p, 'flow-run').click();
	await tid(p, 'act-start').click();
}

/** While the run holds: whether the Run card's Proceed is off. It leaves the prediction on screen. */
async function proceedWaits(p) {
	await tid(p, 'flow-run').click();
	// In the hold's own box, or among the verbs while the stored model's card says what is waited for.
	const waits = await p.locator('[data-testid="review-proceed"], [data-testid="act-proceed"]').first().isDisabled();
	await tid(p, 'flow-predict').click();
	return waits;
}

/** Start, and wait for the hold the check is asked for at. */
async function startToCheck(p) {
	await begin(p);
	await until(p, 'the hold for the check', async () => (await tid(p, 'mimo-predict').isVisible()) && (await phase(p)) === 'model_check', 90_000);
}

async function runCheck(p) {
	await tid(p, 'model-check-go').click();
	await until(p, 'the burst', async () => (await phase(p)) === 'check_burst', 10_000);
	check('while the check plays the page says so', await tid(p, 'model-check-playing').isVisible());
	await until(p, 'the reading', async () => (await attr(p, 'model-check', 'data-verdict')) !== '', 120_000);
}

/** Go on from the prediction, past a gate only with words. */
async function engage(p) {
	await until(p, 'the prediction', async () => ['awaiting_review', 'gate_failed', 'prediction_exceeded'].includes(await phase(p)), 120_000);
	const at = await phase(p);
	check('the gates pass and the prediction is within every ceiling', at === 'awaiting_review', at);
	await tid(p, 'predict-engage-go').click();
	await until(p, 'the ladder', async () => ['engaged', 'full_level'].includes(await attr(p, 'mimo-run-view', 'data-phase')), 60_000);
}

/** Ask the service on the page's own connection, past the screen; `taken`, or its refusal's reason. */
const ask = (p, method, params = {}) =>
	p.evaluate(
		([method, params]) =>
			new Promise((resolve) => {
				const ws = window.controlSocket;
				const id = 9_000_001;
				const read = (m) => {
					if (typeof m.data !== 'string') return;
					const v = JSON.parse(m.data);
					if (v.type !== 'response' || v.id !== id) return;
					ws.removeEventListener('message', read);
					resolve(v.error ? (v.error.reason ?? v.error.message) : 'taken');
				};
				ws.addEventListener('message', read);
				ws.send(JSON.stringify({ type: 'request', id, method, params }));
			}),
		[method, params]
	);

/** Go on past a hold with a reason, under a name typed for it. */
async function reason(p, words) {
	await tid(p, 'model-acknowledge').click();
	await tid(p, 'model-reason-text').fill(words);
	await tid(p, 'model-reason-name').fill('Bench Script');
	await tid(p, 'model-reason-go').click();
}

/** While a person is waited for, no other check is offered, and none is taken. */
async function noSecondCheck(p) {
	check('while a reason is awaited no other check is offered, only a reason and Stop', !(await tid(p, 'model-check-go').isVisible()) && (await tid(p, 'model-acknowledge').isEnabled()) && (await tid(p, 'model-stop').isVisible()));
	const refused = await ask(p, 'mimo_random.model.check');
	check('the service refuses another check by name', refused === 'acknowledgment_awaited', refused);
	check('the page says how many check bursts are left', (await attr(p, 'model-bursts', 'data-left')) === '2', await text(p, 'model-bursts'));
}

async function stop(p) {
	await tid(p, 'act-stop').click();
	await until(p, 'the end', async () => (await attr(p, 'run-state', 'data-state')) === 'finished', 60_000);
}

// ---- the run ----------------------------------------------------------------------------------
console.log('building the control service (release)');
execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
const servicePort = await freePort();
const shellPort = await freePort();
const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
const exe = path.join(TARGET, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
const service = start('sds-control', exe, ['--simulate', '--port', String(servicePort)], { env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } });
await waitFor('the control service', () => service.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
start('shell', process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(shellPort), '--strictPort'], {
	shell: process.platform === 'win32'
});
const URL_ = `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${servicePort}/&theme=light#acquire`;
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok, 60_000);
await station(servicePort, structure('bracket', 420));

const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !HEADED });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
await ctx.addInitScript((draft) => {
	const key = 'hertzforge.acquire.mimo.setup.v1';
	if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(draft));
}, DRAFT);
// The page's connection to the control service, for a request the screen would not send.
await ctx.addInitScript((port) => {
	const send = WebSocket.prototype.send;
	WebSocket.prototype.send = function (data) {
		if (this.url.includes(`:${port}`)) window.controlSocket = this;
		return send.call(this, data);
	};
}, servicePort);
let failed = null;

try {
	// ---- 1: identify, and store the identification ------------------------------------------------
	let a = await openScreen(ctx, URL_);
	await identification(a);
	check('the run identifies unless told otherwise', (await attr(a, 'source-identify', 'aria-checked')) === 'true' && !(await tid(a, 'model-fields').isVisible()));
	await until(a, 'nothing missing before a run', async (p) => (await attr(p, 'mimo-ready', 'data-ready')) === 'true', 60_000);
	await tid(a, 'proceed-to-run').click();
	await until(a, 'the setup applied', async (p) => (await attr(p, 'run-state', 'data-state')) === 'configured', 30_000);
	await tid(a, 'act-start').click();
	await engage(a);
	await stop(a);
	check('a finished run offers to store its identification', await tid(a, 'model-show-store').isVisible());
	await tid(a, 'model-show-store').click();
	await fill(tid(a, 'model-store-path'), MODEL);
	await fill(tid(a, 'store-design'), 'Bracket');
	await fill(tid(a, 'store-serial'), 'SN 1');
	await tid(a, 'model-store-go').click();
	await until(a, 'the model stored', (p) => tid(p, 'model-stored').isVisible(), 30_000);
	const hash = await text(a, 'model-stored-hash');
	check('Store as a Model writes the folder and shows the hash in it', JSON.parse(fs.readFileSync(path.join(MODEL, 'model.json'), 'utf-8')).content_hash === hash, hash.slice(0, 20));
	await tid(a, 'model-stored').scrollIntoViewIfNeeded();
	await shot(a, 'store');

	// ---- 2: start from it on the same structure ---------------------------------------------------
	await identification(a);
	await tid(a, 'source-model').click();
	check('beside Proceed to Run it says that the model is not loaded, and not that nothing is missing', /load the stored model/.test(await text(a, 'flow-check')), await text(a, 'flow-check'));
	await tid(a, 'model-recent').selectOption(MODEL);
	await until(a, 'the preview', (p) => tid(p, 'model-preview').isVisible(), 30_000);
	check('a stored model is picked from the recent ones and previewed: its hash, how it was made, no check yet', (await text(a, 'model-hash')) === hash && /Stored from a test, on the simulator/.test(await text(a, 'model-made')) && (await attr(a, 'model-last-verdict', 'data-verdict')) === '', `${await text(a, 'model-made')}; ${await text(a, 'model-last-verdict')}`);
	await tid(a, 'model-preview').scrollIntoViewIfNeeded();
	await shot(a, 'preview');
	check('the preview compares the model with the setup in force', (await attr(a, 'model-compared', 'data-setup')) === 'remounted' && !(await tid(a, 'model-preview-unapplied').isVisible()) && !(await tid(a, 'model-report').isVisible()), await text(a, 'model-compared'));
	await tid(a, 'model-compared').scrollIntoViewIfNeeded();
	await shot(a, 'preview_compared');
	check('Start at Level is not offered on a setup nobody vouches for', await tid(a, 'model-mode-start_at_level').isDisabled(), await text(a, 'model-level-why'));
	const bin = path.join(MODEL, 'model.bin');
	const whole = fs.readFileSync(bin);
	const cut = Buffer.from(whole);
	cut[cut.length >> 1] ^= 1;
	fs.writeFileSync(bin, cut);
	await tid(a, 'model-load').click();
	await until(a, 'the refusal', (p) => tid(p, 'model-refusal').isVisible(), 30_000);
	check('a model changed after its preview is refused by the load', !(await tid(a, 'model-report').isVisible()), await text(a, 'model-refusal'));
	fs.writeFileSync(bin, whole);
	await load(a, 'Step');
	check('a setup nobody declares untouched is re-mounted, and Start at Level says why it is not offered', (await attr(a, 'model-report', 'data-setup')) === 'remounted' && (await tid(a, 'model-mode-start_at_level').isDisabled()), await text(a, 'model-level-why'));
	await tid(a, 'model-report').scrollIntoViewIfNeeded();
	await shot(a, 'loaded_remounted');
	await tid(a, 'model-untouched').check({ force: true });
	await fill(tid(a, 'model-untouched-why'), 'Nothing was moved since the last run');
	await fill(tid(a, 'model-untouched-name'), 'Bench Script');
	await load(a, 'Step');
	check('declared untouched, the service calls the setup the same', (await attr(a, 'model-report', 'data-setup')) === 'same');
	await load(a, 'Start at Level');
	await tid(a, 'model-untouched').focus();
	check('focusing a switch far down the card scrolls the card, not the shell', (await a.evaluate(() => document.documentElement.scrollTop)) === 0);
	await tid(a, 'model-source').scrollIntoViewIfNeeded();
	await shot(a, 'loaded_same');
	await startToCheck(a);
	check('Proceed waits for the check, and says so', await proceedWaits(a));
	await shot(a, 'check_hold');
	await runCheck(a);
	check('the same structure reads Current', (await attr(a, 'model-check', 'data-verdict')) === 'current', `${await text(a, 'model-worst')}; ${await text(a, 'model-message')}`);
	await shot(a, 'check_current');
	await engage(a);
	check('the run view shows the model held', (await attr(a, 'model-run', 'data-held')) === 'true', await text(a, 'model-run'));
	await until(a, 'full level', async (p) => (await attr(p, 'mimo-run-view', 'data-phase')) === 'full_level', 60_000);
	await a.waitForTimeout(6000);
	check('Start at Level compares with the prediction on the way', /As predicted|Not as predicted/.test(await text(a, 'model-run')), await text(a, 'model-run'));
	await shot(a, 'run_held');
	await stop(a);
	check('a run that held a model has nothing to store', !(await tid(a, 'model-show-store').isVisible()));
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await a.close();

	// ---- 3: the same with a resonance moved ---------------------------------------------------------
	await station(servicePort, structure('bracket-moved', 445));
	a = await openScreen(ctx, URL_);
	await identification(a);
	check('the choice of a model is kept, and the untouched statement is not', (await attr(a, 'source-model', 'aria-checked')) === 'true' && !(await tid(a, 'model-untouched').isChecked()));
	await tid(a, 'model-preview-go').click();
	await until(a, 'the preview', (p) => tid(p, 'model-preview').isVisible(), 30_000);
	check("the preview reads the ledger's last verdict", (await attr(a, 'model-last-verdict', 'data-verdict')) === 'current', await text(a, 'model-last-verdict'));
	await tid(a, 'model-preview').scrollIntoViewIfNeeded();
	await shot(a, 'preview_checked');
	await tid(a, 'model-untouched').check({ force: true });
	await fill(tid(a, 'model-untouched-why'), 'Believed untouched');
	await fill(tid(a, 'model-untouched-name'), 'Bench Script');
	await load(a, 'Step');
	await startToCheck(a);
	await runCheck(a);
	check('a moved resonance reads Changed, and the run is blocked', (await attr(a, 'model-check', 'data-verdict')) === 'changed' && (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && (await tid(a, 'model-blocked').isVisible()), `${await text(a, 'model-worst')}; ${await text(a, 'model-sorting')}`);
	check('the page says why the run is blocked, and names the worst gauge', /over the upper gate/.test(await text(a, 'model-hold')) && /channel \d/.test(await text(a, 'model-worst-gauge')), `${await text(a, 'model-hold')}; ${await text(a, 'model-worst-gauge')}`);
	await noSecondCheck(a);
	await shot(a, 'check_changed');
	await tid(a, 'model-acknowledge').click();
	await tid(a, 'model-reason-text').fill('The added mass is intended');
	check('going on takes a reason and the name of who gives it', !(await tid(a, 'model-reason-go').isEnabled()), await text(a, 'model-reason-why'));
	await tid(a, 'model-reason-name').fill('Bench Script');
	await shot(a, 'acknowledge');
	await tid(a, 'model-reason-go').click();
	await until(a, 'the acknowledgement', (p) => tid(p, 'model-acknowledged').isVisible(), 30_000);
	check('the reason is kept with the run', (await text(a, 'model-acknowledged')).includes('The added mass is intended'), await text(a, 'model-acknowledged'));
	await stop(a);

	// ---- 4: the same on a setup nobody vouches for --------------------------------------------------
	await identification(a);
	await tid(a, 'model-untouched').uncheck({ force: true });
	await load(a, 'Step');
	check("the load shows the model's last verdict on its own unit and setup", (await attr(a, 'model-report', 'data-setup')) === 'remounted' && (await attr(a, 'model-loaded-verdict', 'data-verdict')) === 'changed', await text(a, 'model-loaded-verdict'));
	await startToCheck(a);
	await runCheck(a);
	check('on a re-mounted setup the verdict is Compared Only, and the run is blocked all the same', (await attr(a, 'model-check', 'data-verdict')) === 'compared_only' && (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && /over the upper gate/.test(await text(a, 'model-hold')) && /Over the upper gate/.test(await text(a, 'model-worst')), `${await text(a, 'model-worst')}; ${await text(a, 'model-hold')}`);
	await noSecondCheck(a);
	await tid(a, 'model-check').scrollIntoViewIfNeeded();
	await shot(a, 'check_compared_held');
	await stop(a);
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await a.close();

	// ---- 5: nobody answered that hold, and the structure is as it was ---------------------------------
	await station(servicePort, structure('bracket-again', 420));
	a = await openScreen(ctx, URL_);
	await identification(a);
	await tid(a, 'model-preview-go').click();
	await until(a, 'the preview', (p) => tid(p, 'model-preview').isVisible(), 30_000);
	check('the preview says a hold is still open, by word and shape', /Open Hold.*: read .* on serial SN 1\. .*Model in .*ledger entry \d+/.test(await text(a, 'model-preview-open-hold')) && (await tid(a, 'model-preview-open-hold').locator('[data-mark="fail"]').isVisible()), await text(a, 'model-preview-open-hold'));
	await load(a, 'Step');
	check('the load says so too, before the run starts', /Nobody has given a reason for it/.test(await text(a, 'model-loaded-open-hold')));
	await tid(a, 'model-loaded-open-hold').scrollIntoViewIfNeeded();
	await shot(a, 'loaded_open_hold');
	await startToCheck(a);
	check('the run says before its check that a hold is open', /Open Hold/.test(await text(a, 'model-open-hold')));
	await runCheck(a);
	check('a quiet reading is no answer: the run holds for the earlier check alone', (await attr(a, 'model-would-read', 'data-verdict')) === 'current' && (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && /The run is held: an earlier hold was not acknowledged\.$/.test(await text(a, 'model-hold')), `${await text(a, 'model-worst')}; ${await text(a, 'model-hold')}`);
	await noSecondCheck(a);
	await tid(a, 'model-check').scrollIntoViewIfNeeded();
	await shot(a, 'check_earlier_hold');
	await reason(a, 'The mass was taken off again');
	await until(a, 'the acknowledgement', (p) => tid(p, 'model-acknowledged').isVisible(), 30_000);
	await stop(a);
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await a.close();

	// ---- 6: a resonance more, too small to bring a band to the upper gate -----------------------------
	await station(servicePort, structure('bracket-more', 420, [[760, [0.5, -1], [0.025, -0.032], 100]]));
	a = await openScreen(ctx, URL_);
	await identification(a);
	await load(a, 'Step');
	check('the hold a person answered is no longer open', !(await tid(a, 'model-loaded-open-hold').isVisible()));
	await startToCheck(a);
	await runCheck(a);
	check('a resonance that came holds the run under the upper gate, on a setup nobody vouches for', (await attr(a, 'model-check', 'data-verdict')) === 'compared_only' && (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && /a resonance came or went/.test(await text(a, 'model-hold')) && /(Under the lower gate|Between the gates)/.test(await text(a, 'model-worst')), `${await text(a, 'model-worst')}; ${await text(a, 'model-hold')}`);
	check('beside Compared Only the page says it would read Changed, by word and shape', (await attr(a, 'model-would-read', 'data-verdict')) === 'changed' && /Changed/.test(await text(a, 'model-would-read')) && (await tid(a, 'model-would-read').locator('[data-mark="fail"]').isVisible()));
	await tid(a, 'model-would-read').scrollIntoViewIfNeeded();
	await shot(a, 'check_would_read');
	await stop(a);

	// The hold is on the setup: a run that identifies says so and goes on, and one that would skip
	// that with a saved identification set waits for a person.
	const SET = path.join(DATA_ROOT, 'saved-set');
	const configured = async () => {
		// Apply Setup beside a setup, New Run on the Run card of a run that ended.
		await tid(a, (await tid(a, 'act-apply').isVisible()) ? 'act-apply' : 'act-reset').click();
		await until(a, 'the setup applied', async (p) => (await attr(p, 'run-state', 'data-state')) === 'configured', 30_000);
	};
	await identification(a);
	await tid(a, 'source-identify').click();
	await configured();
	await begin(a);
	await until(a, 'the notice of the hold', (p) => tid(p, 'setup-hold').isVisible(), 60_000);
	check('a run that identifies says that a hold is open on the setup, by word and shape, and is not held', (await attr(a, 'setup-hold', 'data-waiting')) === 'false' && /Open Hold.*so it is not held.*: read .*Model in /.test(await text(a, 'setup-hold')) && (await tid(a, 'setup-hold').locator('[data-mark="fail"]').isVisible()) && !(await tid(a, 'setup-hold-acknowledge').isVisible()), await text(a, 'setup-hold'));
	await shot(a, 'setup_hold_notice');
	await engage(a);
	check('the identification set is saved', (await ask(a, 'mimo_random.identification.save', { path: SET })) === 'taken');
	await stop(a);
	await configured();
	check('the saved set is loaded', (await ask(a, 'mimo_random.identification.load', { path: SET })) === 'taken');
	await begin(a);
	await until(a, 'the hold on the setup', async (p) => (await phase(p)) === 'earlier_hold', 60_000);
	check('a run with a loaded set waits for a person, and says why', (await attr(a, 'setup-hold', 'data-waiting')) === 'true' && /does not measure the article as it is now/.test(await text(a, 'setup-hold-message')) && (await proceedWaits(a)), await text(a, 'setup-hold-message'));
	const past = await ask(a, 'mimo_random.proceed');
	check('the service lets nothing else past it', past === 'acknowledgment_awaited', past);
	await shot(a, 'setup_hold_waiting');
	await tid(a, 'setup-hold-acknowledge').click();
	check('the dialog names every hold the reason closes', (await attr(a, 'model-reason-closes', 'data-count')) === (await attr(a, 'setup-hold-list', 'data-count')), await text(a, 'model-reason-closes'));
	await tid(a, 'model-reason-text').fill('The resonance is known');
	await tid(a, 'model-reason-name').fill('Bench Script');
	await shot(a, 'setup_hold_reason');
	await tid(a, 'model-reason-go').click();
	await engage(a);
	await tid(a, 'flow-predict').click();
	check('after the reason the run goes on, and the page says who gave it and where it is kept', /Reason given: "The resonance is known" \(Bench Script.*It closed .*Recorded in .*model_holds/.test(await text(a, 'setup-hold-acknowledged')), await text(a, 'setup-hold-acknowledged'));
	await stop(a);
	// The same change holds again, for the part that follows.
	await identification(a);
	await tid(a, 'source-model').click();
	await load(a, 'Step');
	check('the reason closed the hold for the setup', !(await tid(a, 'model-loaded-open-hold').isVisible()));
	await startToCheck(a);
	await runCheck(a);
	check('a change that is still there holds the run again', (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && /a resonance came or went/.test(await text(a, 'model-hold')), await text(a, 'model-hold'));
	await stop(a);
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await a.close();

	// ---- 7: the ledger is damaged, and the structure is as it was --------------------------------------
	const ledger = `${MODEL}.ledger.json`;
	const damaged = fs.readFileSync(ledger, 'utf8').slice(0, 200);
	fs.writeFileSync(ledger, damaged);
	const notUsable = async (id) => /Ledger Not Usable.*could not be read/.test(await text(a, id)) && (await tid(a, id).locator('[data-mark="fail"]').isVisible());
	await station(servicePort, structure('bracket-ledger', 420));
	a = await openScreen(ctx, URL_);
	await identification(a);
	await load(a, 'Step');
	check('the preview and the load say the ledger cannot be used, by word and shape', (await notUsable('model-preview-ledger-problem')) && (await notUsable('model-loaded-ledger-problem')), await text(a, 'model-loaded-ledger-problem'));
	check('the hold nobody answered is still known without the ledger, by folder and run', /Open Hold.*: read .*Model in .*whichever model it uses/.test(await text(a, 'model-loaded-open-hold')) && (await text(a, 'model-loaded-open-hold')).includes(path.basename(MODEL)), await text(a, 'model-loaded-open-hold'));
	await tid(a, 'model-loaded-ledger-problem').scrollIntoViewIfNeeded();
	await shot(a, 'loaded_ledger_problem');
	await startToCheck(a);
	await runCheck(a);
	check('a quiet reading does not go on past a ledger that cannot be used', (await attr(a, 'model-would-read', 'data-verdict')) === 'current' && (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && /an earlier hold was not acknowledged.*model's ledger cannot be used|model's ledger cannot be used.*an earlier hold was not acknowledged/i.test(await text(a, 'model-hold')) && (await notUsable('model-ledger-problem')), await text(a, 'model-hold'));
	await tid(a, 'model-ledger-problem').scrollIntoViewIfNeeded();
	await shot(a, 'check_ledger_problem');
	await reason(a, 'The article was looked at');
	await until(a, 'the acknowledgement', (p) => tid(p, 'model-acknowledged').isVisible(), 30_000);
	const last = JSON.parse(fs.readFileSync(ledger, 'utf8')).entries.at(-1).action;
	check('the reason starts a new ledger that says so, and the old file is kept', last.kind === 'accepted_by_person' && /could not be read/.test(last.note) && fs.readFileSync(`${MODEL}.ledger.unusable-1.json`, 'utf8') === damaged, last.note);
	check('the screen says where the reason was recorded', /Recorded in .*\.ledger\.json and .*model_holds/.test(await text(a, 'model-acknowledged')), await text(a, 'model-acknowledged'));
	await stop(a);
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await a.close();

	// ---- 8: a hold that cannot be written -------------------------------------------------------------
	// The service writes through this name, so a folder there keeps the ledger as it is.
	const inTheWay = path.join(DATA_ROOT, `.${path.basename(ledger)}.tmp`);
	// And a file where the register's folder belongs, while that is put away. Simulate mode keeps
	// its own data in a folder of the data root.
	const register = path.join(DATA_ROOT, 'simulate', 'model_holds');
	const registerWritable = (yes) => {
		if (yes) {
			fs.rmSync(register);
			fs.renameSync(`${register}-away`, register);
		} else {
			fs.renameSync(register, `${register}-away`);
			fs.writeFileSync(register, 'in the way');
		}
	};
	await station(servicePort, structure('bracket-unwritten', 445));
	a = await openScreen(ctx, URL_);
	await identification(a);
	await load(a, 'Step');
	check('a new ledger is like any other', !(await tid(a, 'model-loaded-ledger-problem').isVisible()));
	fs.mkdirSync(inTheWay);
	await startToCheck(a);
	// Only now: no run starts from a model while the register cannot be written.
	registerWritable(false);
	await runCheck(a);
	check('a hold that cannot be written says so, by word and shape', /Hold Not Recorded.*Neither .* could be written/.test(await text(a, 'model-not-recorded')) && (await tid(a, 'model-not-recorded').locator('[data-mark="fail"]').isVisible()), await text(a, 'model-not-recorded'));
	await tid(a, 'model-not-recorded').scrollIntoViewIfNeeded();
	await shot(a, 'check_not_recorded');
	await reason(a, 'The article was looked at');
	await until(a, 'the refusal', async (p) => /The Register of Holds Cannot Be Written/.test(await p.locator('body').innerText()), 30_000);
	check('a reason is not taken while it cannot be kept', (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge');
	await a.keyboard.press('Escape');
	check('Escape still closes the dialog after a refusal', !(await tid(a, 'model-reason').isVisible()));
	if (await tid(a, 'model-reason').isVisible()) await tid(a, 'model-reason').getByText('Keep Holding', { exact: true }).click();
	await shot(a, 'acknowledge_refused');
	await stop(a);
	await identification(a);
	await tid(a, 'model-preview-go').click();
	await until(a, 'the preview says so', (p) => tid(p, 'model-preview-not-recorded').isVisible(), 30_000);
	await tid(a, 'model-load').click();
	await until(a, 'the load refused', async (p) => /The Register of Holds Cannot Be Written/.test(await p.locator('body').innerText()), 30_000);
	check('nothing starts from the model meanwhile, and the preview says why', /Hold Not Recorded.*Each load in Step or Start at Level tries again/.test(await text(a, 'model-preview-not-recorded')), await text(a, 'model-preview-not-recorded'));
	await shot(a, 'load_not_recorded');
	registerWritable(true);
	await load(a, 'Step');
	check('once the register can be written it is, and the hold is open like any other', /Nobody has given a reason for it/.test(await text(a, 'model-loaded-open-hold')) && !(await tid(a, 'model-loaded-not-recorded').isVisible()), await text(a, 'model-loaded-open-hold'));
	await startToCheck(a);
	await runCheck(a);
	check('the register keeps a hold that the ledger cannot take, and the message says so', /register of holds keeps it/.test(await text(a, 'model-message')) && !(await tid(a, 'model-not-recorded').isVisible()), await text(a, 'model-message'));
	await reason(a, 'The article was looked at');
	await until(a, 'the acknowledgement', (p) => tid(p, 'model-acknowledged').isVisible(), 30_000);
	check('a reason that only the register has says so', /ledger could not take it.*register of holds only/.test(await text(a, 'model-acknowledged')), await text(a, 'model-acknowledged'));
	await tid(a, 'model-acknowledged').scrollIntoViewIfNeeded();
	await shot(a, 'acknowledged_register');
	await stop(a);
	fs.rmdirSync(inTheWay);
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await a.close();

	// ---- 9: one gauge four times too high --------------------------------------------------------------
	await station(servicePort, structure('bracket-loud', 420, [], 4));
	a = await openScreen(ctx, URL_);
	await identification(a);
	await load(a, 'Step');
	await startToCheck(a);
	await runCheck(a);
	check('a burst ended far over the prediction is Not Judged and still holds for a person, by word and shape', (await attr(a, 'model-check', 'data-verdict')) === 'not_judged_setup' && (await attr(a, 'model-check', 'data-waiting')) === 'acknowledge' && /far over the prediction/.test(await text(a, 'model-hold')) && /The run holds until a person acknowledges it with a reason/.test(await text(a, 'model-message')), `${await text(a, 'model-hold')}; ${await text(a, 'model-message')}`);
	await noSecondCheck(a);
	await tid(a, 'model-check').scrollIntoViewIfNeeded();
	await shot(a, 'check_over_prediction');
	await tid(a, 'model-acknowledge').click();
	check('the dialog says that nothing is driven yet', /Nothing is driven when you confirm/.test(await text(a, 'model-reason-then')), await text(a, 'model-reason-then'));
	await tid(a, 'model-reason-text').fill('The gauge was looked at');
	await tid(a, 'model-reason-name').fill('Bench Script');
	await shot(a, 'acknowledge_over_prediction');
	await tid(a, 'model-reason-go').click();
	await until(a, 'the check offered again', async (p) => (await attr(p, 'model-check', 'data-waiting')) === 'check' && (await tid(p, 'model-check-go').isEnabled()), 30_000);
	check('after the reason the check can be played again, and the page says where the reason is', /The gauge was looked at.*Recorded in the service's register of holds, /.test(await text(a, 'model-acknowledged')), await text(a, 'model-acknowledged'));
	await stop(a);

	// Compare identifies through the same gauge, so it holds for that one finding too.
	await identification(a);
	await load(a, 'Compare');
	await begin(a);
	await until(a, 'the comparison', async (p) => (await tid(p, 'mimo-predict').isVisible()) && (await attr(p, 'model-check', 'data-waiting')) === 'acknowledge', 120_000);
	check('in Compare one gauge that disagrees holds the run, and no check is offered', /one gauge reads apart from the rest/.test(await text(a, 'model-hold')) && !(await tid(a, 'model-check-go').isVisible()) && (await ask(a, 'mimo_random.proceed')) === 'acknowledgment_awaited', await text(a, 'model-hold'));
	await tid(a, 'model-check').scrollIntoViewIfNeeded();
	await shot(a, 'compare_held');
	await reason(a, 'The gauge was replaced');
	await engage(a);
	await stop(a);
} catch (e) {
	failed = e;
	console.error(e);
	try {
		const p = ctx.pages().at(-1);
		if (p) await p.screenshot({ path: path.join(SHOTS, 'failure.png') });
	} catch {
		/* no page */
	}
} finally {
	await browser.close();
	stopAll();
	fs.rmSync(DATA_ROOT, { recursive: true, force: true });
}

const big = shots.filter((s) => s.kb > 1024);
console.log(`\n${results.filter((r) => r.ok).length} of ${results.length} checks passed; ${shots.length} screenshots, largest ${Math.max(0, ...shots.map((s) => s.kb))} kB${big.length ? `; over 1 MB: ${big.map((s) => s.file).join(', ')}` : ''}`);
if (failed || big.length) process.exit(1);
