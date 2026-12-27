// A signed series of tests on the simulator, end to end: the real control service and the shell's
// Series board, driven through the installed Chrome, every check made on what the screen shows.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/series_sim.mjs [--python <python with hertzforge>] [--shots <dir>] [--only 1,6] [--headed]
//
// It builds and starts `sds-control` (release, simulations only, loopback, a free port, a data root
// of its own), the analysis service (a free port) for the report, and the shell's dev server (a free
// port), and stops them. The simulator plays a structure of two gauges and two drives from a plant
// file, in real time; the whole takes some thirty minutes, and `--only` runs the parts named. Not part of `npm test`. No hardware: the
// last parts run on `series_test_service`, an example of the `sds-control` package for tests only,
// whose hardware station is made up and whose agent connects without a certificate.
//
// First, on a connection of its own, it identifies the structure, stores the article model and
// writes the folders of the prepared series.
//
// 1. Two tests, the first signed to start at level: both signatures, each on what is shown; then to
//    the end with no person, each run judged by its pass conditions. The run is watched on its own
//    screen and the top bar comes back. The analysis service makes the report.
// 2. A series with a pass condition nobody here can judge is not signed, and the board says why. In
//    another, a test is stopped, the structure changes, and the check before the test is run again reads
//    Changed: the board shows the reading, its gates and only the releases that rule allows. A person goes on.
// 3. A stop asked for during a test ramps it down and waits for a person, who runs it again; the
//    service is then restarted in the middle of it, and the board opens the saved series, says that
//    a restart stopped it, and a person takes it to the end.
// 4. The abort key ends the test from the board, and again from the test's own screen. At the stop an
//    agent proposes: the board shows it as an agent's, a person puts one proposal aside and takes the
//    other.
// 5. With the made-up hardware station selected the board says Simulator Only.
// 6. A person alone, with no file written by hand: they measure the article on the MIMO Random screen
//    and store the model, save the setup in a project, build a series of three tests on the board from
//    the saved setup and the screen's, save the plan and load it back, sign twice and run it to its end.
// 7. A second unit of the design, signed to go on where a check can only compare; a gauge moved between
//    two tests; and a test left out.
// 8. The check before a test that cannot judge: the article answers under its own noise, then one
//    gauge has gone quiet. Then that gauge is missing from the channel table. Each stops the series
//    before the test, in words that say what to look at, and with all of it put back the test runs.
// 9. The station faults with a test at full level: the drive goes to zero, the series waits, and the
//    test runs again behind a new check.
// 10. A test whose limit margin is so near that its check trips by scatter alone: the board says at the
//    first signature that the series would stop, for which test and why, and takes no signature until the
//    setup is put right. Before the second, the channel table is edited so that it warns, and put back.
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
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const HEADED = args.includes('--headed');
const PREFIX = flag('--prefix') ?? 'series';
const ONLY = flag('--only')?.split(',').map(Number);
const part = (n) => !ONLY || ONLY.includes(n);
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
function structure(name, second, { noise = 0.0005, quiet } = {}) {
	const mode = (f_hz, drive_shape, output_shape) => ({ f_hz, q: 25, drive_shape, output_shape, response: 'acceleration' });
	const reads = (shape) => shape.map((v, i) => (i === quiet ? 0 : v));
	const text = JSON.stringify({
		kind: 'modal',
		name,
		outputs: [1, 2].map((n) => ({ dof: `${n}X+`, quantity: 'acceleration', unit: 'g' })),
		drives: [5, 6].map((n) => ({ dof: `${n}Z+`, unit: 'V' })),
		modes: [mode(180, [1, 0.4], reads([0.8, 0.5])), mode(second, [0.5, -1], reads([0.7, -0.9])), mode(1100, [0.9, 0.8], reads([-0.5, 1]))],
		residual: [2, 0.3, 0.3, 2].map((v, i) => (Math.floor(i / 2) === quiet ? 0 : v)),
		noise_rms: noise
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
	const ws = new WebSocket(typeof port === 'string' ? port : `ws://127.0.0.1:${port}/`);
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
				if (v.error) p?.reject(Object.assign(new Error(`${p.method}: ${v.error.message} ${JSON.stringify(v.error.detail ?? '')}`), { reason: v.error.reason }));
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
async function station(c, plant, rows = ROWS) {
	await c.call('station.select', { kind: 'sim', simulator: { plant } });
	const { revision } = await c.call('channels.get');
	await c.call('channels.set', { revision, channels: rows });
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
	two_people: 'not_required',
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
function prepare(folder, name, starts, hash, recipes = [], over = {}) {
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
				pass_conditions: [],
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
		tests: names.map((n, i) => ({ name: n, module: 'mimo_random', setup: s, start_mode: starts[i], issued: issued(s), recipes })),
		...over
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

/** Load a series the board lists. */
async function load(p, dir) {
	await until(p, 'the series listed', () => tid(p, `series-load-${dir}`).isVisible(), 20_000);
	await tid(p, `series-load-${dir}`).click();
}
/** The rules in the record, as the control service names them. */
const rules = (p) => p.locator('[data-testid="series-record"] tr[data-rule]').evaluateAll((all) => all.map((r) => r.dataset.rule));
/** Another screen changes the station while nothing plays. */
async function restation(p, plant, rows) {
	await tid(p, 'release').click();
	await until(p, 'the seat let go', async () => (await attr(p, 'session-role', 'data-role')) !== 'controller');
	await setStation(plant, rows);
	await takeControl(p);
}

/** Another screen answers the open hold: the model's check there, and a person's name to it. */
async function answerHold(a, folder, reason) {
	await tid(a, 'release').click();
	await until(a, 'the seat let go', async () => (await attr(a, 'session-role', 'data-role')) !== 'controller');
	const c = await connect(servicePort);
	await c.call('session.claim', { name: 'Station setup' });
	const { content_hash } = JSON.parse(fs.readFileSync(path.join(SERVICE_ROOT, folder, 'series.json'), 'utf8')).model.stored;
	await c.call('mimo_random.setup', { setup: setup(true) });
	await c.call('mimo_random.model.load', { path: MODEL, mode: 'step', identity: IDENTITY, content_hash });
	await c.call('mimo_random.start');
	const waits = (what) => c.until('mimo_random.status', `the run waiting to ${what}`, (st) => st.model?.waiting === what, 60_000);
	await waits('check');
	await c.call('mimo_random.model.check');
	await waits('acknowledge');
	await c.call('mimo_random.model.acknowledge', { reason, operator: PERSON });
	await c.call('mimo_random.stop');
	await c.until('mimo_random.status', 'its end', (st) => st.state === 'finished', 60_000);
	await c.call('session.release');
	c.close();
	await takeControl(a);
}

async function sign(p, phase, untouched) {
	await until(p, `the ${phase} signature`, async () => (await attr(p, 'series-sign', 'data-phase')) === phase, 120_000);
	await until(p, 'what is signed', () => tid(p, 'sheet-test-0').isVisible(), 20_000);
	if (phase === 'setups') {
		// The curves come a moment later, and nothing below them may move when they do.
		const rooms = p.locator('[data-testid="series-sign"] [data-testid="curves-room"]');
		// What is to be read comes first, with a room for each test's curves.
		await until(p, 'what is to be signed', () => rooms.first().isVisible(), 20_000);
		const tall = () => rooms.evaluateAll((all) => all.map((e) => Math.round(e.getBoundingClientRect().height)));
		const before = await tall();
		await until(p, 'the curves', async () => (await p.locator('[data-testid="series-sign"] [data-testid="curves-words"]').count()) === (await rooms.count()), 20_000);
		const after = await tall();
		if (before.join() !== after.join()) throw new Error(`the curves moved what is below them: ${before} to ${after}`);
	}
	if (untouched) {
		await tid(p, 'sign-untouched').focus();
		const seen = await tid(p, 'sign-untouched').evaluate((e) => {
			const r = e.getBoundingClientRect();
			return r.top >= 0 && r.bottom <= innerHeight;
		});
		if (!seen) throw new Error('the switch has the focus and is out of view');
		await tid(p, 'sign-untouched').check({ force: true });
		await fill(tid(p, 'sign-untouched-reason'), untouched);
	}
	await tid(p, 'sign-read').check();
	await tid(p, 'sign-operator').fill(PERSON);
	await tid(p, 'sign-act').click();
}
/** Who signs and releases here. */
const PERSON = 'Robin Person';

async function release(p, choice, reason, untouched) {
	const stops = await text(p, 'series-stops');
	await tid(p, `release-${choice}`).click();
	if (untouched) {
		await tid(p, 'release-untouched').check({ force: true });
		await fill(tid(p, 'release-untouched-reason'), untouched);
	}
	await tid(p, 'release-reason').fill(reason);
	await tid(p, 'release-operator').fill(PERSON);
	await tid(p, 'release-act').click();
	// Until the service answers, the board still shows the stop being released.
	await until(p, 'the release to be taken', async () => (await stateOf(p)) !== 'stopped' || (await text(p, 'series-stops')) !== stops);
}

async function putDown(p, reason) {
	const panel = tid(p, 'series-put-down');
	if (!(await tid(p, 'unload-reason').isVisible())) await panel.locator('summary').click();
	await tid(p, 'unload-reason').fill(reason);
	await tid(p, 'unload-act').click();
	await until(p, 'the series put down', () => tid(p, 'series-prepared').isVisible(), 20_000);
}

/** Load a prepared series, sign both times and see it run. */
async function begin(p, dir) {
	if (!(await tid(p, 'series-prepared').isVisible())) await until(p, 'what is prepared', () => tid(p, 'series-prepared').isVisible(), 20_000);
	await load(p, dir);
	await sign(p, 'series');
	await reached(p, 'ready');
	await tid(p, 'series-start').click();
	await sign(p, 'setups', 'Nothing was moved since the model was measured');
	await reached(p, 'running');
}
const releases = async (p) => p.locator('[data-testid="series-stop"] input[name="release"]').evaluateAll((all) => all.map((i) => i.value).join(' '));
const chosen = (p) => p.locator('[data-testid="series-stop"] input[name="release"]:checked').count();
const testRuns = (p) => until(p, 'the test playing', async () => (await tid(p, 'series-abort').isVisible()) && /full level/i.test(await text(p, 'series-now')), 120_000);

// ---- the run ----------------------------------------------------------------------------------
console.log('building the control service (release)');
execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--bin', 'sds-control', '--example', 'series_test_service', '--locked'], { cwd: ROOT, stdio: 'inherit' });
const servicePort = await freePort();
const shellPort = await freePort();
const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
const exe = path.join(TARGET, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
// No recipe of the analysis service answers here: a series with a pass condition only it could judge is not signed.
const nobody = await freePort();
const serve = () => start('sds-control', exe, ['--simulate', '--port', String(servicePort), '--analysis', `ws://127.0.0.1:${nobody}/`], { env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } });
let service = serve();
const up = () => waitFor('the control service', () => service.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
await up();
start('shell', process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(shellPort), '--strictPort'], {
	shell: process.platform === 'win32'
});
const analysisPort = await freePort();
start('analysis', PYTHON, ['-m', 'hertzforge', 'serve', '--port', String(analysisPort)]);
const urlOf = (control) => `http://127.0.0.1:${shellPort}/?control=${control}&analysis=ws://127.0.0.1:${analysisPort}/&theme=light#acquire`;
const URL_ = urlOf(`ws://127.0.0.1:${servicePort}/`);
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok, 60_000);
const BRACKET = structure('bracket', 420);
const MOVED = structure('bracket-moved', 445);

/** The station as a person at another screen would leave it. */
async function setStation(plant, rows) {
	const c = await connect(servicePort);
	await c.call('session.claim', { name: 'Station setup' });
	await station(c, plant, rows);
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
const whole = prepare('whole', 'Bracket, Vertical', ['at_level', 'step'], hash, [{ name: 'run.pass_conditions', version: 1, parameters: { lines_percent: 90, limit_over_db: 0, alarms: 'recorded' } }]);
const proposed = prepare('proposed', 'Bracket, Proposed', ['step'], hash, [{ name: 'run.pass_conditions', version: 1, parameters: { lines_percent: 90, alarms: 'recorded' } }]);
const OWN = { name: 'run.pass_conditions', version: 1, parameters: { lines_percent: 90, alarms: 'recorded' } };
const unit = prepare('unit', 'Bracket, Second Unit', ['step', 'step', 'step'], hash, [OWN], { unit: 'SN 2', identity: { ...IDENTITY, unit: { serial: 'SN 2' } }, on_compared: 'step' });
const unjudged = prepare('unjudged', 'Bracket, Unjudged', ['step', 'step'], hash, [{ name: 'random.within_tolerance', version: 1 }]);
const moved = prepare('moved', 'Bracket, Changed', ['step'], hash, [OWN]);
const checked = prepare('checked', 'Bracket, Checked', ['step'], hash, [OWN]);
const faulted = prepare('faulted', 'Bracket, Faulted', ['step'], hash, [OWN]);
/** Every setup of a prepared series, with a limit on the sum of its gauges at this margin. */
const limited = (folder, db) => {
	const dir = path.join(SERVICE_ROOT, folder);
	const change = (file, of) => {
		const v = JSON.parse(fs.readFileSync(path.join(dir, file), 'utf8'));
		for (const s of of(v)) s.setup.channels.virtual_limits = [{ label: 'Sum of the Gauges', unit: 'g', weights: [1, 1], ceiling: 0.002, abort_margin_db: db }];
		fs.writeFileSync(path.join(dir, file), JSON.stringify(v));
	};
	change('series.json', (v) => v.tests);
	change('revisions/1.json', (v) => [v]);
};
const near = prepare('near', 'Bracket, Near Limit', ['step'], hash, [OWN]);
limited(near, 3);
const stopped = prepare('stopped', 'Bracket, Stopped', ['step'], hash, [OWN]);

const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
// What a person has set up on the MIMO Random screen: short frames and a short schedule; the rest is usual.
await ctx.addInitScript((draft) => {
	const key = 'hertzforge.acquire.mimo.setup.v1';
	if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(draft));
}, {
	title: 'Bracket Life',
	estimation: { fs_hz: 4096, n_pts: 1024, frames_per_loop: 8 },
	identification: { frames: 128, noise_frames: 16 },
	control: { level_ramp_s: 1, shutdown_ramp_s: 1 },
	schedule: { mode: 'auto', levels: [{ db: -12, dwell_s: 5 }, { db: -6, dwell_s: 5 }, { db: 0, dwell_s: 0 }], full_level_s: 15 }
});
let failed = null;

try {
	// ---- 1: two tests to the end with no person after the second signature ------------------------
	let a = await openBoard(ctx, URL_);
	check('with none loaded the board says why it waits', /Take control first/.test(await text(a, 'series-load')));
	await takeControl(a);
	await until(a, 'what is prepared', (p) => tid(p, 'series-prepared').isVisible(), 20_000);
	if (part(1)) {
	await shot(a, '01_none');
	await load(a, whole);
	await until(a, 'the first signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'series');
	const terms = await text(a, 'series-sign');
	check('the first signature shows the series, its model, policy and each start mode', terms.includes(hash) && /Notches/.test(terms) && /Start at Level/.test(terms) && /Start From the Model/.test(terms));
	check('it says what each test drives, in engineering units, and what judges it', (await text(a, 'sheet-test-0')).includes('g rms') && /Abort Lines/.test(await text(a, 'sheet-test-0')) && /90 percent of the lines/.test(await text(a, 'sheet-test-0')));
	check('it says why no agent signs, and waits until it is read', /person's act/.test(await text(a, 'sign-no-agent')) && (await attr(a, 'sign-act', 'aria-disabled')) === 'true');
	await tid(a, 'sign-read').check();
	check('a signature waits for a name', (await attr(a, 'sign-act', 'aria-disabled')) === 'true' && /name/.test(await text(a, 'sign-why')), await text(a, 'sign-why'));
	await shot(a, '02_first_signature');
	await sign(a, 'series');
	await reached(a, 'ready');
	await shot(a, '03_ready');
	await tid(a, 'series-start').click();
	await until(a, 'the second signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'setups', 60_000);
	await until(a, 'what it shows', (p) => tid(p, 'sheet-test-0').isVisible(), 20_000);
	const exact = await text(a, 'series-sign');
	check('the second shows both exact revisions, by hash, what changed, and nothing outside', [1, 2].every((n) => exact.includes(sha(`Life ${n} B-t1`))) && /399 to 431 Hz/.test(exact) && /Nothing Is Outside/.test(await text(a, 'sign-outside')));
	check('it asks for the name again', (await tid(a, 'sign-operator').inputValue()) === '');
	await until(a, 'the curves', async (p) => /largest change is -2 dB/.test(await text(p, 'curves-words')), 10_000);
	check('it draws the issued reference and the tailored one, and says where they differ the most', (await tid(a, 'curves-Life 1').locator('canvas, svg').count()) > 0, await text(a, 'curves-words'));
	await shot(a, '04_second_signature');
	await tid(a, 'curves-words').scrollIntoViewIfNeeded();
	await shot(a, '04b_curves');
	await sign(a, 'setups', 'Nothing was moved since the model was measured');
	await reached(a, 'running');
	check('while it runs Stop is in reach, and says what it does', (await attr(a, 'series-stop-act', 'aria-disabled')) === 'false' && /ramps a test under way down/.test(await text(a, 'series-stop-words')));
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
	check('the record names the rule of each decision', await rules(a).then((all) => ['signed_series', 'signed_setups', 'before_current', 'run_completed', 'after_current', 'series_completed'].every((r) => all.includes(r))));
	check('the first test started at level, as signed and only after a Current check', /at level/i.test(record));
	check('each run was judged by the pass conditions that were signed', (await rules(a)).filter((r) => r === 'run_completed').length === 2);
	check('it says that one person signed both', (await text(a, 'series-same-person')).includes(PERSON), await text(a, 'series-same-person'));
	check('the record names who signed, and their seat', record.includes(PERSON) && /At \S/.test(record));
	await shot(a, '07_completed');
	await tid(a, 'series-record').scrollIntoViewIfNeeded();
	await shot(a, '08_record');
	const kept = tid(a, 'series-record').locator('[data-testid="curves-Life 1"]');
	await kept.locator('summary').click();
	await until(a, "the record's curves", () => kept.locator('[data-testid="curves-words"]').isVisible(), 10_000);
	check('the record has the curves of each revision kept', /largest change is -2 dB/.test((await kept.textContent()) ?? ''));

	// The report, by the analysis service from the series' folder.
	await until(a, 'the report offered', async (p) => (await attr(p, 'series-report-act', 'aria-disabled')) === 'false', 60_000);
	await tid(a, 'series-report-act').click();
	await until(a, 'the Report workspace', async (p) => (await attr(p, 'rail-report', 'aria-current')) === 'page', 60_000).catch(async (err) => {
		throw new Error(`${err.message}: ${await text(a, 'series-report-why')}`);
	});
	await until(a, 'the report drawn', async (p) => (await p.locator('[data-block] table').count()) >= 7, 30_000);
	const report = ((await a.locator('[data-block]').allTextContents()) ?? []).join(' ');
	check('the report says what was signed and by whom, each step and check, and the model', [PERSON, hash, 'The Check Before Read Current', 'It never stopped for a person.'].every((w) => report.includes(w)));
	await shot(a, '08b_report');
	await tid(a, 'rail-acquire').click();
	await until(a, 'the board again', (p) => tid(p, 'series-screen').isVisible());
	}

	// ---- 2: the structure changes between the tests ------------------------------------------------
	if (part(2)) {
	await load(a, unjudged);
	await until(a, 'what would stop it', (p) => tid(p, 'sign-would-stop').isVisible(), 20_000);
	await tid(a, 'sign-read').check();
	await tid(a, 'sign-operator').fill(PERSON);
	check('a series with a pass condition nobody here can judge is not signed, and says so for each test', (await attr(a, 'sign-act', 'aria-disabled')) === 'true' && /Life 1.*random\.within_tolerance.*Life 2/s.test(await text(a, 'sign-would-stop')), await text(a, 'sign-would-stop'));
	await shot(a, '09_not_judged_not_signed');
	await putDown(a, 'Nobody here can judge it');
	await begin(a, moved);
	await testRuns(a);
	await tid(a, 'series-stop-act').click();
	await stoppedBy(a, 'run_ended');
	check('no release is chosen for the person', (await chosen(a)) === 0 && (await attr(a, 'release-act', 'aria-disabled')) === 'true' && /Choose what to do/.test(await text(a, 'release-why')));
	await restation(a, MOVED);
	await release(a, 'again', 'The cables were looked at', 'Believed untouched');
	await stoppedBy(a, 'before_changed');
	check('the check before the test is run again reads Changed, and the board shows it against its gates', (await attr(a, 'series-stop', 'data-rule')) === 'before_changed' && /Changed/.test(await text(a, 'found-check')) && /The gates/.test(await text(a, 'found-check')), await text(a, 'stop-why'));
	check('only the releases of that rule are offered', (await releases(a)) === 'end leave_out again go_on', await releases(a));
	check('and none is chosen, the most cautious first', (await chosen(a)) === 0 && (await attr(a, 'release-act', 'aria-disabled')) === 'true');
	await shot(a, '10_stopped_changed');
	await tid(a, 'release-go_on').click();
	check('a release waits for a reason', (await attr(a, 'release-act', 'aria-disabled')) === 'true' && /reason/.test(await text(a, 'release-why')));
	await tid(a, 'release-reason').fill('x');
	await tid(a, 'release-operator').fill('');
	check('and for a name', (await attr(a, 'release-act', 'aria-disabled')) === 'true' && /name/.test(await text(a, 'release-why')), await text(a, 'release-why'));
	await release(a, 'go_on', 'The added stiffness is intended');
	await stoppedBy(a, 'after_changed');
	await shot(a, '11_stopped_changed_after');
	await release(a, 'go_on', 'Known since the check before');
	await reached(a, 'completed');
	check('its outcome says that the article does not read as its model', /reads Changed/.test(await text(a, 'series-outcome')), await text(a, 'series-outcome'));
	check('it went on to its end by a person, each release with its reason', (await text(a, 'series-record')).includes('Reason given: The added stiffness is intended'), `${await text(a, 'series-stops')} stops`);
	}

	// ---- 3: a stop, a resume, and a restart of the service ------------------------------------------
	if (part(3)) {
	await restation(a, BRACKET);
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
	check('the board says a series was interrupted', /was interrupted/.test(await text(a, 'series-interrupted')), await text(a, 'series-interrupted'));
	check('the saved series are listed after a restart', !!mine, saved.join(' '));
	await shot(a, '15_saved');
	await tid(a, mine).click();
	await stoppedBy(a, 'run_ended');
	check('the board says that a restart stopped it, and that nothing went on by itself', (await attr(a, 'series-stop', 'data-restart')) === 'true', await text(a, 'stop-why'));
	await shot(a, '16_after_a_restart');
	await release(a, 'again', 'The service was restarted', 'Nobody was at the article');
	await reached(a, 'completed');
	check('a person takes it to the end after the restart', (await text(a, 'series-runs')) === '1 of 1');
	}

	// ---- 6: a series made, signed and run by a person alone -----------------------------------------
	if (part(6)) {
	await restation(a, BRACKET);
	await tid(a, 'series-build').scrollIntoViewIfNeeded();
	check('the builder says what it wants first, and builds nothing yet', (await attr(a, 'plan-build', 'aria-disabled')) === 'true', await text(a, 'plan-why'));
	await shot(a, '20_builder_empty');
	await tid(a, 'plan-to-mimo').click();
	await until(a, 'the MIMO Random screen', (p) => tid(p, 'mimo-screen').isVisible());
	// After a series' test, the screen stands at that run.
	await tid(a, 'flow-setup').click();
	await until(a, 'nothing missing before a run', async (p) => (await attr(p, 'mimo-ready', 'data-ready')) === 'true', 60_000);
	await a.keyboard.press(process.platform === 'darwin' ? 'Meta+k' : 'Control+k');
	await tid(a, 'palette-input').fill('New Project');
	await tid(a, 'palette-row-act:new-project').click();
	// The series' runs were read into this project and nobody saved it: the app asks first.
	await until(a, 'the question about the unsaved project', (p) => tid(p, 'ask').isVisible(), 10_000);
	check('New Project asks before it lets unsaved changes go', /has unsaved changes\. Discard them\?/.test(await text(a, 'ask-text')), await text(a, 'ask-text'));
	await tid(a, 'ask-ok').click();
	await until(a, 'the question answered', async (p) => (await tid(p, 'ask').count()) === 0, 10_000);
	await until(a, 'a project', async (p) => (await attr(p, 'setup-save', 'aria-disabled')) === 'false', 30_000);
	await tid(a, 'setup-save').click();
	await fill(tid(a, 'setup-save-name'), 'Bracket Life A');
	await tid(a, 'setup-save-go').click();
	await until(a, 'the setup saved', async (p) => (await text(p, 'setup-origin')).includes('Bracket Life A'), 30_000);
	// The service still holds the series' setup, and Proceed to Run does not replace another's.
	await tid(a, 'act-apply').click();
	await until(a, 'the setup applied', async (p) => (await attr(p, 'run-state', 'data-state')) === 'configured', 30_000);
	await tid(a, 'proceed-to-run').click();
	await tid(a, 'act-start').click();
	await until(a, 'the prediction', async (p) => (await tid(p, 'mimo-predict').isVisible()) && (await attr(p, 'mimo-predict', 'data-phase')) === 'awaiting_review', 120_000);
	await tid(a, 'predict-engage-go').click();
	await until(a, 'the end of the test', async (p) => (await attr(p, 'run-state', 'data-state')) === 'finished', 120_000);
	await tid(a, 'model-show-store').click();
	await fill(tid(a, 'model-store-path'), path.join(SERVICE_ROOT, 'models-bracket-by-hand'));
	await fill(tid(a, 'store-design'), 'Bracket by Hand');
	await fill(tid(a, 'store-serial'), 'SN 3');
	await tid(a, 'model-store-go').click();
	await until(a, 'the model stored', (p) => tid(p, 'model-stored').isVisible(), 30_000);
	await tid(a, 'test-type-back').click();
	await tid(a, 'test-type-series').click();
	await until(a, 'the board', (p) => tid(p, 'series-screen').isVisible());
	await until(a, 'the saved setup offered', (p) => tid(p, 'plan-add-Bracket Life A').isVisible(), 30_000);
	await tid(a, 'plan-add-Bracket Life A').click();
	await until(a, 'the first test', (p) => tid(p, 'plan-test-0').isVisible(), 20_000);
	await tid(a, 'plan-add-screen').click();
	await tid(a, 'plan-test-0').getByRole('button', { name: 'Copy Bracket Life A' }).click();
	check('three tests stand in order, each with a name of its own', (await a.locator('[data-testid="plan-tests"] > li').count()) === 3, `${await tid(a, 'plan-test-0-name').inputValue()}; ${await tid(a, 'plan-test-1-name').inputValue()}; ${await tid(a, 'plan-test-2-name').inputValue()}`);
	check('every term starts at its cautious value', (await tid(a, 'plan-drifted').inputValue()) === 'person' && (await tid(a, 'plan-compared').inputValue()) === 'person' && (await tid(a, 'plan-people').inputValue()) === 'required');
	await fill(tid(a, 'plan-name'), 'Bracket, by Hand');
	const made = await tid(a, 'plan-model').locator('option', { hasText: 'Bracket by Hand' }).getAttribute('value');
	await tid(a, 'plan-model').selectOption(made);
	check("the serial number is the model's own until another is typed", (await tid(a, 'plan-unit').inputValue()) === 'SN 3');
	for (const i of [0, 1, 2]) {
		await fill(tid(a, `plan-test-${i}-revision`), 'B');
		await fill(tid(a, `plan-test-${i}-lines`), 85);
		await tid(a, `plan-test-${i}-alarms`).selectOption('recorded');
	}
	await fill(tid(a, 'plan-by'), PERSON);
	// These setups need more of the drive than the cautious share: the person says so, and signs it.
	check('the drive starts at the cautious share', (await tid(a, 'plan-drive').inputValue()) === '80');
	await fill(tid(a, 'plan-drive'), 95);
	await tid(a, 'plan-people').selectOption('not_required');
	await tid(a, 'series-build').scrollIntoViewIfNeeded();
	await shot(a, '21_builder_filled');
	await tid(a, 'plan-build').scrollIntoViewIfNeeded();
	await shot(a, '22_builder_terms');
	const [file] = await Promise.all([a.waitForEvent('download'), tid(a, 'plan-save').click()]);
	const planFile = path.join(DATA_ROOT, 'plan.json');
	await file.saveAs(planFile);
	await tid(a, 'plan-clear').click();
	check('cleared, the plan is empty', await tid(a, 'plan-empty').isVisible());
	await tid(a, 'plan-file').setInputFiles(planFile);
	await until(a, 'the plan back', async (p) => (await p.locator('[data-testid="plan-tests"] > li').count()) === 3, 20_000);
	check('a saved plan comes back whole and is ready to build', (await attr(a, 'plan-build', 'aria-disabled')) === 'false', await text(a, 'plan-why'));
	await tid(a, 'plan-build').click();
	await until(a, 'the first signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'series', 30_000);
	check('what was built waits for its first signature, with nothing played', (await stateOf(a)) === 'unsigned' && (await text(a, 'series-runs')) === '0 of 3');
	await shot(a, '23_built');
	await sign(a, 'series');
	await reached(a, 'ready');
	await tid(a, 'series-start').click();
	await sign(a, 'setups', 'Nothing was moved since the model was measured');
	await reached(a, 'completed', 600_000);
	check('a series made, signed and run by a person ran its three tests', (await text(a, 'series-runs')) === '3 of 3', await text(a, 'series-outcome'));
	await shot(a, '24_built_completed');
	}

	// ---- 7: a second unit, a gauge moved, and a test left out -----------------------------------------
	if (part(7)) {
	await restation(a, BRACKET);
	await begin(a, unit);
	await until(a, 'the first test done', async (p) => (await rules(p)).some((r) => r.startsWith('after_')) || (await stateOf(p)) === 'stopped', 180_000);
	const went = await rules(a);
	check('a second unit is compared only, and goes on as signed', went.includes('model_other_unit') && went.includes('before_compared_step') && went.includes('after_compared_step'), went.join(' '));
	await shot(a, '25_second_unit');
	await tid(a, 'series-stop-act').click();
	await until(a, 'the stop', async (p) => (await stateOf(p)) === 'stopped', 60_000);
	await restation(a, BRACKET, ROWS.map((r) => (r.index === 2 ? { ...r, node: 7 } : r)));
	await until(a, 'the change said', async (p) => /channel table is not as it was signed/.test(await text(p, 'stop-why')), 20_000);
	check('a gauge moved on the table takes both signatures back, and the stop says what changed', /2X\+.*7X\+/s.test(await text(a, 'stop-why')), await text(a, 'stop-why'));
	await shot(a, '26_gauge_moved');
	const last = (await releases(a)).split(' ').includes('resume') ? 'resume' : 'again';
	await release(a, last, 'A gauge was moved', undefined);
	await until(a, 'the first signature asked for again', async (p) => (await stateOf(p)) === 'unsigned' && (await tid(p, 'sign-would-stop').isVisible()), 60_000);
	check('released, nothing goes on: the series is shown again, with what would stop it on this table', (await attr(a, 'series-sign', 'data-phase')) === 'series', await text(a, 'sign-would-stop'));
	await shot(a, '28_signatures_taken_back');
	await restation(a, BRACKET);
	await until(a, 'the table judged again', async (p) => !(await tid(p, 'sign-would-stop').isVisible()), 20_000);
	check('the old table put back does not make the signatures stand again', (await stateOf(a)) === 'unsigned');
	const stops = await text(a, 'series-stops');
	await sign(a, 'series');
	await sign(a, 'setups');
	// its run, not the moment before it: a stop between two steps leaves no check to leave out
	await until(a, 'the check under way', async (p) => (await stateOf(p)) === 'running' && (await tid(p, 'series-abort').isVisible()), 60_000);
	await tid(a, 'series-stop-act').click();
	await until(a, 'the second stop by a person', async (p) => (await stateOf(p)) === 'stopped' && (await text(p, 'series-stops')) !== stops, 60_000);
	check('a check stopped by a person can be left out with its test', (await releases(a)).split(' ').includes('leave_out'), `${await attr(a, 'series-stop', 'data-rule')}: ${await releases(a)}`);
	await release(a, 'leave_out', 'This test is done another day');
	await until(a, 'the next step', async (p) => (await stateOf(p)) !== 'stopped', 60_000);
	await until(a, 'the end', async (p) => ['ended', 'completed', 'stopped'].includes(await stateOf(p)), 240_000);
	check('a test left out is counted as one, and the series does not call itself completed', (await stateOf(a)) === 'ended' && /left out/.test(await text(a, 'series-outcome')), `${await stateOf(a)}: ${(await stateOf(a)) === 'stopped' ? await text(a, 'stop-why') : await text(a, 'series-outcome')}`);
	await shot(a, '27_left_out');
	}

	// ---- 8: a check that cannot judge, and a gauge missing from the table ------------------------------
	if (part(8)) {
	// Noise about as strong as the burst's answer, and under the lines that would cut the burst.
	await restation(a, structure('noisy', 420, { noise: 0.45 }));
	await begin(a, checked);
	await until(a, 'the check to stop the series', async (p) => (await stateOf(p)) === 'stopped', 240_000);
	const went = (await rules(a)).filter((r) => r.startsWith('before_'));
	check('a check whose burst cannot be read is repeated once, then stops the series', went.reverse().join(' ') === 'before_burst_again before_burst', `${went.join(' ')}: ${await text(a, 'stop-why')}`);
	check('it says Not Judged, and the test was not run', /Not Judged/.test(await text(a, 'series-stop')) && (await text(a, 'series-runs')) === '0 of 1' && !(await releases(a)).includes('go_on'), await releases(a));
	await shot(a, '30_not_judged_burst');
	const next = async (rule, reason) => {
		const seen = await text(a, 'series-stops');
		await release(a, 'again', reason, 'Only the station was looked at');
		await until(a, `a stop by ${rule}`, async (p) => (await stateOf(p)) === 'stopped' && (await text(p, 'series-stops')) !== seen, 240_000);
		return attr(a, 'series-stop', 'data-rule');
	};
	await restation(a, structure('quiet', 420, { quiet: 1 }));
	let rule = await next('before_setup_fault', 'The noise is gone');
	check('a gauge that has gone quiet stops the series and is named', rule === 'before_setup_fault' && /2X\+/.test(await text(a, 'series-stop')), `${rule}: ${await text(a, 'stop-why')}`);
	await shot(a, '31_not_judged_setup');
	await restation(a, BRACKET, ROWS.filter((r) => r.index !== 2));
	await until(a, 'the change said', async (p) => /channel table is not as it was signed/.test(await text(p, 'stop-why')), 20_000);
	check('a gauge missing from the channel table takes the signatures back, and is named', /2X\+/.test(await text(a, 'stop-why')), await text(a, 'stop-why'));
	await shot(a, '32_gauge_missing');
	await release(a, 'again', 'The cable is back');
	await until(a, 'why it cannot be shown', async (p) => (await stateOf(p)) === 'unsigned' && (await tid(p, 'sign-not-shown').isVisible()), 20_000);
	await tid(a, 'sign-read').check();
	await tid(a, 'sign-operator').fill(PERSON);
	check('and on that table it cannot be signed', (await attr(a, 'sign-act', 'aria-disabled')) === 'true' && /Channel 2/.test(await text(a, 'sign-not-shown')), await text(a, 'sign-not-shown'));
	await restation(a, BRACKET);
	// The stopped runs left a hold open, and only a person closes one.
	await until(a, 'the hold said', async (p) => (await tid(p, 'sign-would-stop').isVisible()) && /earlier hold/.test(await text(p, 'sign-would-stop')), 20_000);
	check('put back, the hold left open is said and keeps the series from its signature', (await attr(a, 'sign-act', 'aria-disabled')) === 'true', await text(a, 'sign-would-stop'));
	await shot(a, '34_earlier_hold');
	await answerHold(a, `prepared/checked`, 'The gauge was quiet, and it is replaced');
	await until(a, 'nothing that would stop it', async (p) => !(await tid(p, 'sign-would-stop').isVisible()), 20_000);
	await sign(a, 'series');
	await sign(a, 'setups', 'Only the station was looked at');
	await reached(a, 'completed', 240_000);
	check('answered by a person, the test runs and the series completes', (await text(a, 'series-runs')) === '1 of 1', await text(a, 'series-outcome'));
	}

	// ---- 10: a series that would stop is not signed ---------------------------------------------------
	if (part(10)) {
	const ready = async () => {
		await tid(a, 'sign-read').check();
		await tid(a, 'sign-operator').fill(PERSON);
	};
	const off = () => attr(a, 'sign-act', 'aria-disabled');
	await load(a, near);
	await until(a, 'the first signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'series', 20_000);
	await ready();
	const said = await text(a, 'sign-would-stop');
	check('a series that would stop says so before the first signature, with the test and the reason', /Life 1:.*scatter.*Sum of the Gauges/s.test(said), said);
	check('and it cannot be signed', (await off()) === 'true' && /would stop/.test(await text(a, 'sign-why')), await text(a, 'sign-why'));
	await tid(a, 'sign-act').click({ force: true });
	await a.waitForTimeout(500);
	check('pressing Sign the Series does nothing', (await stateOf(a)) === 'unsigned');
	await tid(a, 'sign-would-stop').scrollIntoViewIfNeeded();
	await shot(a, '35_would_stop');
	await tid(a, 'sheet-later').scrollIntoViewIfNeeded();
	check('what only a measurement can tell is said before signing', /the check before each test measures it/.test(await text(a, 'sheet-later')));
	await shot(a, '36_known_once_measured');
	limited(near, 4.5);
	await tid(a, 'series-put-down').locator('summary').click();
	await tid(a, 'unload-act').click();
	await load(a, near);
	await until(a, 'nothing that would stop it', async (p) => !(await tid(p, 'sign-would-stop').isVisible()), 20_000);
	await sign(a, 'series');
	await reached(a, 'ready');
	await tid(a, 'series-start').click();
	await until(a, 'the second signature', async (p) => (await attr(p, 'series-sign', 'data-phase')) === 'setups', 60_000);
	await restation(a, BRACKET, ROWS.map((r) => (r.index === 1 ? { ...r, iepe_bias_v: 10 } : r)));
	await until(a, 'the channel table judged', (p) => tid(p, 'sign-would-stop').isVisible(), 20_000);
	await ready();
	check('a channel table that would stop the tests refuses the second signature too', (await off()) === 'true', await text(a, 'sign-would-stop'));
	await tid(a, 'sign-would-stop').scrollIntoViewIfNeeded();
	await shot(a, '37_would_stop_second');
	await restation(a, BRACKET);
	await until(a, 'the table judged again', async (p) => !(await tid(p, 'sign-would-stop').isVisible()), 20_000);
	await sign(a, 'setups', 'Nothing was moved since the model was measured');
	await reached(a, 'running');
	check('put right, both signatures are taken and the series runs', true);
	await tid(a, 'series-stop-act').click();
	await until(a, 'the stop', async (p) => (await stateOf(p)) === 'stopped', 60_000);
	}
	await tid(a, 'release').click();
	await a.close();
	service.child.kill('SIGTERM');

	if (part(4) || part(5) || part(9)) {
	// ---- 4: the abort key, and an agent's proposals ----------------------------------------------------
	const made = start('series_test_service', path.join(TARGET, 'release', 'examples', process.platform === 'win32' ? 'series_test_service.exe' : 'series_test_service'), [SERVICE_ROOT], { stdio: ['pipe', 'pipe', 'pipe'] });
	await waitFor('the test service', () => made.log.join('').includes('\n'), 30_000);
	const at = JSON.parse(made.log.join('').split('\n')[0]);
	{
		const c = await connect(at.people);
		await c.call('session.claim', { name: 'Station setup' });
		await station(c, BRACKET);
		await c.call('session.release');
		c.close();
	}
	if (part(4)) {
	const agent = await connect(at.agents);
	const refusedAs = async (method, params) => agent.call(method, params).then(() => 'taken', (err) => err.reason ?? err.message);
	a = await openBoard(ctx, urlOf(at.people));
	await takeControl(a);
	await begin(a, proposed);
	await testRuns(a);
	const keys = await attr(a, 'series-abort', 'aria-keyshortcuts');
	await a.keyboard.press('Control+Period');
	await stoppedBy(a, 'run_ended', 15_000);
	check('the abort key ends the test from the board', /abort/i.test(await text(a, 'stop-why')), `${keys}: ${await text(a, 'stop-why')}`);

	const proposals = a.locator('[data-testid^="proposal-"][data-taken]');
	const propose = async (choice, reason) => {
		await agent.call('series.propose', { choice, reason });
		const { proposals: standing } = (await agent.call('series.status')).stop;
		await until(a, 'the proposal', async (p) => standing.length === 1 && (await proposals.count()) === 1 && (await tid(p, `proposal-${standing[0].seq}`).isVisible()), 10_000);
		return standing[0];
	};
	const first = await propose('go_on', 'The response was inside its bands to the end');
	check("an agent's proposal is shown as an agent's, by word and by mark", /An Agent Proposes/.test((await proposals.textContent()) ?? '') && (await proposals.locator('[data-mark="agent"]').count()) === 1);
	check('it releases nothing and chooses nothing', (await stateOf(a)) === 'stopped' && (await chosen(a)) === 0);
	check('the agent cannot release the stop, nor put a proposal aside', (await refusedAs('series.release', { choice: 'go_on', reason: 'x', operator: 'x' })) === 'person_only' && (await refusedAs('series.put_aside', { proposal: first.seq, operator: 'x' })) === 'person_only');
	await shot(a, '17_agent_proposes');
	check('putting one aside waits for a name', (await attr(a, `proposal-aside-${first.seq}`, 'aria-disabled')) === 'true');
	await tid(a, 'release-operator').fill(PERSON);
	await tid(a, `proposal-aside-${first.seq}`).click();
	await until(a, 'the proposal put aside', async () => (await proposals.count()) === 0, 10_000);
	check('a proposal put aside goes, and the stop stays', (await stateOf(a)) === 'stopped' && JSON.stringify(await agent.call('series.record', {})).includes('"put_aside"'));
	const again = await propose('again', 'The abort was a key press, and no gauge was over its limit');
	await tid(a, `proposal-take-${again.seq}`).click();
	check('taking one chooses its release, and still waits for the person\'s own reason', (await tid(a, 'release-again').locator('input').isChecked()) && (await attr(a, 'release-act', 'aria-disabled')) === 'true' && /reason/.test(await text(a, 'release-why')));
	await tid(a, 'release-untouched').check({ force: true });
	await fill(tid(a, 'release-untouched-reason'), 'Nobody went near it');
	await tid(a, 'release-reason').fill('Agreed, the key was pressed on purpose');
	await tid(a, 'release-operator').fill(PERSON);
	await tid(a, 'release-act').click();
	await until(a, 'the release to be taken', async (p) => (await stateOf(p)) !== 'stopped');
	await reached(a, 'running');
	check('the record says whose proposal was taken, and who released', (await agent.call('series.read')).stops.at(-1).release.proposal === again.seq && (await agent.call('series.read')).stops.at(-1).release.by === PERSON);
	await testRuns(a);
	await tid(a, 'series-watch').click();
	await until(a, "the run's own screen", (p) => tid(p, 'mimo-screen').isVisible());
	await a.keyboard.press('Control+Period');
	await until(a, 'the abort by its key', async () => (await agent.call('series.status')).state === 'stopped', 15_000);
	check("the abort key ends the test from the test's own screen", /abort/i.test((await agent.call('series.status')).stop.why.join(' ')));
	await tid(a, 'series-pill-go').click();
	await until(a, 'the board', (p) => tid(p, 'series-screen').isVisible());
	await release(a, 'end', 'The check of the key is done');
	await reached(a, 'ended');
	await tid(a, 'release').click();
	await a.close();
	agent.close();
	}

	// ---- 9: the station faults during a test -----------------------------------------------------------
	if (part(9)) {
	a = await openBoard(ctx, urlOf(at.people));
	await takeControl(a);
	await begin(a, faulted);
	await testRuns(a);
	made.child.stdin.write('fault\n');
	await stoppedBy(a, 'run_ended', 15_000);
	check('a station fault ends the test, and the series says so', /station faulted/.test(await text(a, 'stop-why')) && /to zero/.test(await text(a, 'stop-why')), await text(a, 'stop-why'));
	await shot(a, '33_station_fault');
	await release(a, 'again', 'The module is back', 'Nobody went near it');
	await reached(a, 'completed', 240_000);
	check('run again behind a new check, the series completes', (await rules(a)).filter((r) => r === 'before_current').length === 2, (await rules(a)).join(' '));
	await tid(a, 'release').click();
	await a.close();
	}

	// ---- 5: a hardware station -------------------------------------------------------------------------
	if (part(5)) {
	{
		const c = await connect(at.people);
		await c.call('session.claim', { name: 'Station setup' });
		await c.call('station.select', { kind: 'ni', devices: at.devices });
		await c.call('session.release');
		c.close();
	}
	const h = await openBoard(ctx, urlOf(at.people));
	await until(h, 'the notice', (p) => tid(p, 'series-simulator-only').isVisible());
	check("with a hardware station the board says Simulator Only, in the service's words", (await text(h, 'series-simulator-only')).includes('A series runs on the simulator only, and a hardware station is selected.'));
	await takeControl(h);
	const loads = tid(h, `series-load-${whole}`);
	await loads.waitFor();
	const simulatorOnly = 'A series runs on the simulator only, and a hardware station is selected.';
	check(
		'Load waits there, and says why in words',
		(await loads.getAttribute('aria-disabled')) === 'true' && (await loads.getAttribute('title')) === simulatorOnly && (await text(h, 'series-load-why')) === simulatorOnly,
		await text(h, 'series-load-why')
	);
	{
		const c = await connect(at.people);
		const held = await c.call('series.status');
		c.close();
		check('and no series is loaded on it: what was there stays', held.name !== 'Bracket, Vertical' && (await stateOf(h)) === held.state, `${held.name}, ${held.state}`);
	}
	await shot(h, '18_simulator_only');
	}
	}
} catch (err) {
	failed = err;
	const p = ctx.pages()[0];
	if (p) await p.screenshot({ path: path.join(SHOTS, `${PREFIX}_failed.png`) }).catch(() => {});
} finally {
	await browser.close();
}

stopAll();
fs.rmSync(DATA_ROOT, { recursive: true, force: true });
const count = `${results.filter((r) => r.ok).length} of ${results.length} checks passed; ${shots.length} screenshots in ${SHOTS}`;
if (failed) {
	// The count holds only the checks that were reached, so a run a step ended early never reads as a pass.
	console.error(failed);
	console.log(`FAILED before its end: ${count}`);
	process.exit(1);
}
console.log(count);
process.exit(0);
