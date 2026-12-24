// A signed series of tests on the simulator, end to end: the real control service and the shell's
// Series board, driven through the installed Chrome, every check made on what the screen shows.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/series_sim.mjs [--shots <dir>] [--headed]
//
// It builds and starts `sds-control` (release, simulations only, loopback, a free port, a data root
// of its own) and the shell's dev server (a free port), and stops both. The simulator plays a
// structure of two gauges and two drives from a plant file, in real time; the whole takes a few
// minutes. Not part of `npm test`. No hardware: the one screen of a hardware station is the
// service's station list rewritten on its way to the page, and nothing is started on it.
//
// First, on a connection of its own, it identifies the structure, stores the article model and
// writes the folders of three prepared series.
//
// 1. Two tests, the first signed to start at level: both signatures, each on what is shown; then to
//    the end with no person. The run is watched on its own screen and the top bar comes back.
// 2. A pass condition nothing can judge stops the series after its first test. The structure then
//    changes, a person goes on, and the check before the second test reads Changed and stops it: the
//    board shows the reading, its gates and only the releases that rule allows. A person goes on.
// 3. A stop asked for during a test ramps it down and waits for a person, who runs it again; the
//    service is then restarted in the middle of it, and the board opens the saved series, says that
//    a restart stopped it, and a person takes it to the end.
//
// Screenshots (1,440 by 900): `<prefix>_<name>-<theme>.png` (prefix `series`), each in both themes.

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
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-series'));
const HEADED = args.includes('--headed');
const PREFIX = flag('--prefix') ?? 'series';
fs.mkdirSync(SHOTS, { recursive: true });
const DATA_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-series-data-'));
// Under --simulate the service keeps its own folder of the data root.
const SERVICE_ROOT = path.join(DATA_ROOT, 'simulate');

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
		} catch (err) {
			if (err.final) throw err;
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

/** What is on the screen, in both themes. */
async function shot(page, name) {
	for (const theme of ['light', 'dark']) {
		const file = path.join(SHOTS, `${PREFIX}_${name}-${theme}.png`);
		await page.evaluate((t) => {
			document.documentElement.dataset.theme = t;
			if (document.activeElement instanceof HTMLElement) document.activeElement.blur();
		}, theme);
		await page.waitForTimeout(250);
		await page.screenshot({ path: file });
		shots.push(file);
	}
	await page.evaluate(() => (document.documentElement.dataset.theme = 'light'));
	console.log(`      screenshots ${PREFIX}_${name}-light.png and -dark.png`);
}

async function fill(locator, value) {
	await locator.fill(String(value));
	await locator.blur();
}

// ---- the structure, and the same with one resonance moved ---------------------------------------
function structure(name, second) {
	const mode = (f_hz, drive_shape, output_shape) => ({ f_hz, q: 25, drive_shape, output_shape, response: 'acceleration' });
	const text = JSON.stringify({
		kind: 'modal',
		name,
		outputs: [1, 2].map((n) => ({ dof: `${n}X+`, quantity: 'acceleration', unit: 'g' })),
		drives: [5, 6].map((n) => ({ dof: `${n}Z+`, unit: 'V' })),
		modes: [mode(180, [1, 0.4], [0.8, 0.5]), mode(second, [0.5, -1], [0.7, -0.9]), mode(1100, [0.9, 0.8], [-0.5, 1])],
		residual: [2, 0.3, 0.3, 2],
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

/** A connection of its own to the service: `call`, and `until` a topic's data is as wanted. */
async function connect(port) {
	const ws = new WebSocket(`ws://127.0.0.1:${port}/`);
	const pending = new Map();
	const seen = new Map();
	let id = 0;
	await new Promise((resolve, reject) => {
		ws.onerror = () => reject(new Error('cannot reach the service'));
		ws.onmessage = (m) => {
			if (typeof m.data !== 'string') return;
			const v = JSON.parse(m.data);
			if (v.type === 'hello') resolve();
			else if (v.type === 'event') seen.set(v.topic, v.data);
			else if (v.type === 'response') {
				const p = pending.get(v.id);
				pending.delete(v.id);
				if (v.error) p?.reject(new Error(`${p.method}: ${v.error.message} ${JSON.stringify(v.error.detail ?? '')}`));
				else p?.resolve(v.result);
			}
		};
	});
	return {
		call: (method, params = {}) =>
			new Promise((resolve, reject) => {
				pending.set(++id, { resolve, reject, method });
				ws.send(JSON.stringify({ type: 'request', id, method, params }));
			}),
		until: (topic, what, test, ms) => waitFor(what, () => seen.has(topic) && test(seen.get(topic)), ms),
		close: () => ws.close()
	};
}

/** Put a structure and its channel table on the station. */
async function station(c, plant) {
	await c.call('station.select', { kind: 'sim', simulator: { plant } });
	const { revision } = await c.call('channels.get');
	await c.call('channels.set', { revision, channels: ROWS });
}

// ---- the prepared series ------------------------------------------------------------------------
const FULL_S = 12;
const BAND = [100, 1400];
const DF = 4;

/** Random at both gauges, flat and independent of each other. `review` holds it for the check. */
function setup(review) {
	const freqs = [];
	for (let f = BAND[0]; f <= BAND[1]; f += DF) freqs.push(f);
	return {
		title: 'Bracket Random',
		article: 'Bracket',
		channels: {
			controls: [1, 2].map((channel) => ({ channel, alarm_db: [3, 3], abort_db: [6, 6] })),
			drives: [3, 4].map((channel) => ({ channel, ceiling_vrms: 5, abort_vrms: null }))
		},
		space: { kind: 'physical' },
		reference: { kind: 'inline', freqs_hz: freqs, n: 2, re: freqs.flatMap(() => [LEVEL, 0, LEVEL]), im: freqs.flatMap(() => [0, 0, 0]) },
		law: { id: 'pinv_closed', params: {} },
		estimation: { fs_hz: 4096, n_pts: 1024, frames_per_loop: 16, window: 'hann', overlap: 0.5, memory_loops: 4 },
		identification: { level_db: -20, frames: 160, noise_frames: 16, coherence_floor: 0.5, condition_limit: 1000, review },
		control: { frf: 'update', level_ramp_s: 0, shutdown_ramp_s: 1, max_loops_out: 5 },
		schedule: { mode: 'auto', full_level_s: FULL_S, levels: [{ db: -12, dwell_s: 6 }, { db: -9, dwell_s: 6 }, { db: -6, dwell_s: 6 }, { db: -3, dwell_s: 6 }, { db: 0 }] },
		backend: { kind: 'sim' }
	};
}
const LEVEL = 1e-4;

/** The setup with its reference lowered by `db` from 400 to 430 Hz at both gauges. */
function notched(s, db) {
	const r = structuredClone(s.reference);
	const n = r.re.length / r.freqs_hz.length;
	r.re = r.re.map((v, i) => (r.freqs_hz[Math.floor(i / n)] >= 400 && r.freqs_hz[Math.floor(i / n)] <= 430 ? v * 10 ** (-db / 10) : v));
	return { ...s, reference: r };
}

const issued = (s) => [1, 2].map((g) => ({ gauge: `${g}X+`, frequency_hz: s.reference.freqs_hz, psd: s.reference.re.filter((_, i) => i % 3 === (g === 1 ? 0 : 2)) }));

const POLICY = {
	format: 'hertzforge-tailoring-policy/2',
	by: 'A. Engineer',
	at: '2026-12-23',
	basis: 'notch agreement 4',
	classes: {
		feasibility: { state: 'not_allowed', gauges: [], response_share: 0.7, drive_share: 0.8 },
		notches: { state: 'without_person', most: 1, never: [[900, 1100]], bands: [{ low: 300, high: 600, owner: 'A. Engineer', limit_channel: null, deepest_db: 3, widest_octaves: 0.5, basis: 'agreed' }] },
		reference: { state: 'not_allowed', bands: [] },
		reshape: { state: 'not_allowed', gauges: [], bands: [] }
	}
};
const canonical = (v) => (Array.isArray(v) ? `[${v.map(canonical)}]` : v && typeof v === 'object' ? `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonical(v[k])}`)}}` : JSON.stringify(v));
const sha = (text) => createHash('sha256').update(text).digest('hex');

const IDENTITY = { design: { name: 'Bracket', part_number: 'B-1', revision: 'A' }, unit: { serial: 'SN 1' }, fixture: { name: 'Plate' }, mounting: { torque: '12 N m' } };

/** The folder of a prepared series: what a person signs, and the tailored revision of each test. */
function prepare(folder, name, starts, hash, recipes = []) {
	const dir = path.join(SERVICE_ROOT, 'prepared', folder);
	fs.mkdirSync(path.join(dir, 'revisions'), { recursive: true });
	fs.cpSync(MODEL, path.join(dir, 'model'), { recursive: true });
	const s = setup(true);
	const names = starts.map((_, i) => `Life ${i + 1}`);
	const write = (file, v) => fs.writeFileSync(path.join(dir, file), JSON.stringify(v));
	write('series.json', {
		format: 'hertzforge-series-run/1',
		name,
		series: {
			format: 'hertzforge-test-series/1',
			title: '',
			notes: '',
			environment: 'Life',
			policy: { name: 'Agreement 4', sha256: sha(canonical(POLICY)) },
			tests: names.map((n) => ({
				name: n,
				control_law: 'each control by itself',
				pass_conditions: recipes.length ? ['within 3 dB'] : [],
				levels: [{ db: 0, duration_s: FULL_S }],
				specification: { name: `${n} Random`, object: n, revision: 'B', sha256: sha(`${n} B`) }
			}))
		},
		policy: POLICY,
		source: 'SIM',
		design: 'Bracket',
		unit: 'SN 1',
		identity: IDENTITY,
		model: { stored: { content_hash: hash } },
		on_drifted: 'step',
		on_compared: 'person',
		tests: names.map((n, i) => ({ name: n, module: 'mimo_random', setup: s, start_mode: starts[i], issued: issued(s), recipes }))
	});
	names.forEach((n, i) =>
		write(`revisions/${i + 1}.json`, {
			revision: 'B-t1',
			issued_sha256: sha(`${n} B`),
			specification_sha256: sha(`${n} B-t1`),
			derivation_sha256: sha(`${n} derivation`),
			model_hash: hash,
			level: 0,
			controls: ['1X+', '2X+'],
			control_law: 'each control by itself',
			changes: [{ class: 'notches', start_hz: 399, stop_hz: 431, depth_db: 2 }],
			outside: [],
			setup: notched(s, 2)
		})
	);
	return `prepared/${folder}`;
}
const MODEL = path.join(DATA_ROOT, 'bracket-model');

// ---- the board ----------------------------------------------------------------------------------
const stateOf = (p) => attr(p, 'series-state', 'data-state');
const reached = (p, state, ms = 180_000) =>
	until(p, `the series to be ${state}`, async () => {
		const now = await stateOf(p);
		if (now === 'stopped' && state !== 'stopped') throw Object.assign(new Error(`stopped by ${await attr(p, 'series-stop', 'data-rule')}: ${await text(p, 'stop-why')}`), { final: true });
		return now === state;
	}, ms);
const stoppedBy = (p, rule, ms = 180_000) => until(p, `a stop by ${rule}`, async () => (await stateOf(p)) === 'stopped' && (await attr(p, 'series-stop', 'data-rule')) === rule, ms);

async function openBoard(ctx, url) {
	const p = await ctx.newPage();
	await p.goto(url);
	await until(p, 'the chooser', async () => (await attr(p, 'conn-control', 'data-status')) === 'open' && (await tid(p, 'test-type-chooser').isVisible()));
	await tid(p, 'test-type-series').click();
	await until(p, 'the Series board', () => tid(p, 'series-screen').isVisible());
	return p;
}

async function takeControl(p) {
	await tid(p, 'claim').click();
	await until(p, 'control', async () => (await attr(p, 'session-role', 'data-role')) === 'controller');
}

async function sign(p, phase, untouched) {
	await until(p, `the ${phase} signature`, async () => (await attr(p, 'series-sign', 'data-phase')) === phase, 120_000);
	if (untouched) {
		await tid(p, 'sign-untouched').check({ force: true });
		await fill(tid(p, 'sign-untouched-reason'), untouched);
	}
	await tid(p, 'sign-read').check();
	await tid(p, 'sign-act').click();
}

async function release(p, choice, reason, untouched) {
	const stops = await text(p, 'series-stops');
	await tid(p, `release-${choice}`).click();
	if (untouched) {
		await tid(p, 'release-untouched').check({ force: true });
		await fill(tid(p, 'release-untouched-reason'), untouched);
	}
	await tid(p, 'release-reason').fill(reason);
	await tid(p, 'release-act').click();
	// Until the service answers, the board still shows the stop being released.
	await until(p, 'the release to be taken', async () => (await stateOf(p)) !== 'stopped' || (await text(p, 'series-stops')) !== stops);
}

/** Load a prepared series, sign both times and see it run. */
async function begin(p, dir) {
	await tid(p, 'series-path').fill(dir);
	await tid(p, 'series-load-act').click();
	await sign(p, 'series');
	await reached(p, 'ready');
	await tid(p, 'series-start').click();
	await sign(p, 'setups', 'Nothing was moved since the model was measured');
	await reached(p, 'running');
}
const releases = async (p) => p.locator('[data-testid="series-stop"] input[name="release"]').evaluateAll((all) => all.map((i) => i.value).join(' '));
const testRuns = (p) => until(p, 'the test playing', async () => (await tid(p, 'series-abort').isVisible()) && /Now ?Run/.test(await text(p, 'series-bar')), 120_000);

// ---- the run ----------------------------------------------------------------------------------
console.log('building the control service (release)');
execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
const servicePort = await freePort();
const shellPort = await freePort();
const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
const exe = path.join(TARGET, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
const serve = () => start('sds-control', exe, ['--simulate', '--port', String(servicePort)], { env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } });
let service = serve();
const up = () => waitFor('the control service', () => service.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
await up();
start('shell', process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(shellPort), '--strictPort'], {
	shell: process.platform === 'win32'
});
const URL_ = `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${servicePort}/&theme=light#acquire`;
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok, 60_000);
const BRACKET = structure('bracket', 420);
const MOVED = structure('bracket-moved', 445);

/** The station as a person at another screen would leave it. */
async function setStation(plant) {
	const c = await connect(servicePort);
	await c.call('session.claim', { name: 'Station setup' });
	await station(c, plant);
	await c.call('session.release');
	c.close();
}

// The article model: identified once, and stored.
let hash;
{
	const c = await connect(servicePort);
	await c.call('session.claim', { name: 'Survey' });
	await station(c, BRACKET);
	await c.call('mimo_random.setup', { setup: setup(false) });
	await c.call('mimo_random.start');
	await c.until('mimo_random.status', 'the first level', (d) => d.phase === 'engaged', 120_000);
	hash = (await c.call('mimo_random.model.store', { path: MODEL, identity: IDENTITY })).model.content_hash;
	await c.call('mimo_random.stop');
	await c.until('mimo_random.status', 'the end', (d) => d.state === 'finished', 60_000);
	await c.call('session.release');
	c.close();
}
console.log(`article model ${hash}`);
const whole = prepare('whole', 'Bracket, Vertical', ['at_level', 'step'], hash);
const moved = prepare('moved', 'Bracket, Changed', ['step', 'step'], hash, [{ name: 'random.within_tolerance', version: 1 }]);
const stopped = prepare('stopped', 'Bracket, Stopped', ['step'], hash);

const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
let failed = null;

try {
	// ---- 1: two tests to the end with no person after the second signature ------------------------
	let a = await openBoard(ctx, URL_);
	check('with none loaded the board offers a folder, and says why it waits', /Take control first/.test(await text(a, 'series-load')));
	await takeControl(a);
	await shot(a, '01_none');
	await tid(a, 'series-path').fill(whole);
	await tid(a, 'series-load-act').click();
	await until(a, 'the first signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'series');
	const terms = await text(a, 'series-sign');
	check('the first signature shows the series, its model, policy and each start mode', terms.includes(hash) && /Notches/.test(terms) && /Start at Level/.test(terms) && /Step/.test(terms));
	check('it says why no agent signs, and waits until it is read', /person_only/.test(await text(a, 'sign-no-agent')) && (await attr(a, 'sign-act', 'aria-disabled')) === 'true');
	await shot(a, '02_first_signature');
	await sign(a, 'series');
	await reached(a, 'ready');
	await shot(a, '03_ready');
	await tid(a, 'series-start').click();
	await until(a, 'the second signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'setups', 60_000);
	const exact = await text(a, 'series-sign');
	check('the second shows both exact revisions, by hash, what changed, and nothing outside', [1, 2].every((n) => exact.includes(sha(`Life ${n} B-t1`))) && /Notch, 399 to 431 Hz, 2 dB deep/.test(exact) && /Nothing/.test(await text(a, 'sign-outside')));
	await shot(a, '04_second_signature');
	await sign(a, 'setups', 'Nothing was moved since the model was measured');
	await reached(a, 'running');
	check('while it runs Stop is in reach, and says what it does', (await attr(a, 'series-stop-act', 'aria-disabled')) === 'false' && /controlled stop/.test(await text(a, 'series-stop-words')));
	await shot(a, '05_running');
	await testRuns(a);
	await tid(a, 'series-watch').click();
	await until(a, "the run's own screen", (p) => tid(p, 'mimo-screen').isVisible());
	check('from the run the top bar shows the series, with its Stop', (await tid(a, 'series-pill').isVisible()) && (await tid(a, 'series-pill-stop').isEnabled()), await text(a, 'series-pill'));
	await shot(a, '06_watching_the_run');
	await tid(a, 'series-pill-go').click();
	await until(a, 'the board', (p) => tid(p, 'series-screen').isVisible());
	await reached(a, 'completed', 240_000);
	check('it ran both tests with no person', (await text(a, 'series-runs')) === '2 of 2' && (await text(a, 'series-stops')) === '0');
	const record = await text(a, 'series-record');
	check('the record names the rule of each decision', ['signed_series', 'signed_setups', 'before_current', 'run_completed', 'after_current', 'series_completed'].every((r) => record.includes(r)));
	check('the first test started at level, as signed and only after a Current check', /at level/i.test(record));
	await shot(a, '07_completed');
	await tid(a, 'series-record').scrollIntoViewIfNeeded();
	await shot(a, '08_record');

	// ---- 2: the structure changes between the tests ------------------------------------------------
	await begin(a, moved);
	await stoppedBy(a, 'run_recipe');
	check('a pass condition nothing judges is not a pass: the series stops', /Not Judged/.test(await text(a, 'found-run')), await text(a, 'stop-why'));
	await shot(a, '09_stopped_pass_condition');
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller');
	await setStation(MOVED);
	await takeControl(a);
	await release(a, 'go_on', 'The levels were read by hand', 'Believed untouched');
	await stoppedBy(a, 'before_changed');
	check('the check before the second test reads Changed, and the board shows it against its gates', (await attr(a, 'series-stop', 'data-rule')) === 'before_changed' && /Changed/.test(await text(a, 'found-check')) && /Gates/.test(await text(a, 'found-check')), await text(a, 'stop-why'));
	check('only the releases of that rule are offered', (await releases(a)) === 'go_on again leave_out end', await releases(a));
	await tid(a, 'release-go_on').click();
	check('a release waits for a reason', (await attr(a, 'release-act', 'aria-disabled')) === 'true' && /reason/.test(await text(a, 'release-why')));
	await shot(a, '10_stopped_changed');
	await release(a, 'go_on', 'The added stiffness is intended');
	await stoppedBy(a, 'run_recipe');
	await release(a, 'go_on', 'The levels were read by hand');
	await stoppedBy(a, 'after_changed');
	await shot(a, '11_stopped_changed_after');
	await release(a, 'go_on', 'Known since the check before');
	await reached(a, 'completed');
	check('it went on to its end by a person, each release with its reason', (await text(a, 'series-record')).includes('Reason given: The added stiffness is intended'), `${await text(a, 'series-stops')} stops`);

	// ---- 3: a stop, a resume, and a restart of the service ------------------------------------------
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller');
	await setStation(BRACKET);
	await takeControl(a);
	await begin(a, stopped);
	await testRuns(a);
	await tid(a, 'series-stop-act').click();
	await until(a, 'Stopping on the board', async (p) => /Stopping/.test(await text(p, 'series-state')) || (await stateOf(p)) === 'stopped', 10_000);
	await shot(a, '12_stopping');
	await stoppedBy(a, 'run_ended');
	check('a stop ramps the test down and waits for a person', /stop/i.test(await text(a, 'stop-why')), await text(a, 'stop-why'));
	await shot(a, '13_stopped_by_a_person');
	await release(a, 'again', 'Stopped to look at the cables', 'Only the cables were looked at');
	await reached(a, 'running');
	await testRuns(a);
	service.child.kill('SIGKILL');
	await until(a, 'the connection lost', async (p) => (await attr(p, 'conn-control', 'data-status')) !== 'open', 30_000);
	await shot(a, '14_service_gone');
	service = serve();
	await up();
	await setStation(BRACKET);
	await until(a, 'the page connected again', async (p) => (await attr(p, 'conn-control', 'data-status')) === 'open' && (await stateOf(p)) === 'none', 60_000);
	if ((await attr(a, 'session-role', 'data-role')) !== 'controller') await takeControl(a);
	await tid(a, 'series-saved').scrollIntoViewIfNeeded();
	const saved = await tid(a, 'series-saved').locator('button').evaluateAll((all) => all.map((b) => b.dataset.testid));
	const mine = saved.find((s) => /Stopped/.test(s));
	check('the saved series are listed after a restart', !!mine, saved.join(' '));
	await shot(a, '15_saved');
	await tid(a, mine).click();
	await stoppedBy(a, 'run_ended');
	check('the board says that a restart stopped it, and that nothing went on by itself', (await attr(a, 'series-stop', 'data-restart')) === 'true', await text(a, 'stop-why'));
	await shot(a, '16_after_a_restart');
	await release(a, 'again', 'The service was restarted', 'Nobody was at the article');
	await reached(a, 'completed');
	check('a person takes it to the end after the restart', (await text(a, 'series-runs')) === '1 of 1');
	await tid(a, 'release').click();
	await a.close();

	// ---- 4: a hardware station -----------------------------------------------------------------------
	const hw = await browser.newContext({ viewport: { width: 1440, height: 900 } });
	const h = await hw.newPage();
	await h.routeWebSocket(new RegExp(`:${servicePort}`), (page) => {
		const server = page.connectToServer();
		server.onMessage((m) => {
			if (typeof m !== 'string' || !m.includes('"selected"')) return page.send(m);
			const v = JSON.parse(m);
			const list = v.result?.selected ? v.result : v.data?.selected ? v.data : null;
			if (list) Object.assign(list.selected, { source: 'HARDWARE', class: 'hardware' });
			page.send(JSON.stringify(v));
		});
	});
	await h.goto(URL_);
	await until(h, 'the chooser', (p) => tid(p, 'test-type-chooser').isVisible());
	await tid(h, 'test-type-series').click();
	await until(h, 'the notice', (p) => tid(p, 'series-simulator-only').isVisible());
	check("on a hardware station the board says Simulator Only, in the service's words", (await text(h, 'series-simulator-only')).includes('A series runs on the simulator only, and a hardware station is selected.'));
	await shot(h, '17_simulator_only');
	await hw.close();
} catch (err) {
	failed = err;
	const p = ctx.pages()[0];
	if (p) await p.screenshot({ path: path.join(SHOTS, `${PREFIX}_failed.png`) }).catch(() => {});
}

await browser.close();
stopAll();
fs.rmSync(DATA_ROOT, { recursive: true, force: true });
console.log(`${results.filter((r) => r.ok).length} of ${results.length} checks passed; ${shots.length} screenshots in ${SHOTS}`);
if (failed) {
	console.error(failed);
	process.exit(1);
}
process.exit(0);
