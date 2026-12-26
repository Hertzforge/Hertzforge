// A single-shaker test started from a stored model, on the simulator, end to end: the real control
// service and the shell, driven through the installed Chrome, every check made on what the screen
// shows.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/stored_model_sim.mjs --type random|mixed|twr [--from-model-finder [--shipped]]
//                                           [--shots <dir>] [--headed]
//
// With --shipped the service is `sds-control` itself, as it ships, and the simulator plays what it
// plays when no structure is given: part A alone, Random by a start at level.
//
// It builds and starts the control service as `stored_model_bench` (an example of `sds-control`: the
// service itself plays no structure from a file in Mixed Mode and TWR), release, simulations only,
// loopback, a free port, a data root of its own, at four times the clock; and the shell's dev server
// (a free port). It stops both. The simulator plays a structure of two gauges and one drive from a
// plant file. Not part of `npm test`.
//
// 1. The run identifies unless told otherwise. After it, Store as a Model writes the identification
//    into a new folder and shows its hash.
// 2. The model is picked and previewed: how it was made, its hash, what the start costs with and
//    without a burst. The setup is re-mounted until it is declared untouched. Loaded in Step with
//    the check after the run, the run holds, reads Current and goes on holding the model; the check
//    after the run is recorded.
// 3. The next run takes that check in place of a burst.
// 4. On the structure with one resonance moved, the check reads Changed and the run waits for a
//    person: no other check is offered, and the service refuses one. Nobody answers.
// 5. On the structure as it was, the preview and the load say a hold is open, and the run waits
//    after a quiet reading too, until a reason is given; it then goes on.
// 6. A model of two levels: the preview says both and the one read, and the quieter one asked for is
//    the one read. The same structure reads Current by it.
// 7. On the structure in noise the burst reads Not Judged, and nothing starts from the model.
// 8. On the moved structure a person goes on with a name and a reason; the check after that run reads
//    Changed against the model, and the finished run is not held by it.
//
// With --from-model-finder the model is not stored from a run of the test type: Model Finder climbs
// the structure on its own screen and stores it, and the test type starts from that. The table has
// one control gauge and one limit gauge. In place of 1 to 8:
//
// A. Model Finder's model is picked and previewed: made by Model Finder, its levels, the one read.
//    Loaded in Step, the check reads Current and the run goes to its end from the model.
// B. Model Finder is held on a structure that changes with level, and is stopped there. The next
//    start of the test type on the same channels says that hold is open and whose it is, waits for a
//    person after a quiet check, and goes on with a name and a reason. Model Finder then starts
//    without holding for it.
//
// Screenshots (1,440 by 900, both themes): `<type>_<name>_<theme>.png`.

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
const TYPE = flag('--type') ?? 'random';
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-stored-model'));
const HEADED = args.includes('--headed');
const SHIPPED = args.includes('--shipped');
const FROM_FINDER = SHIPPED || args.includes('--from-model-finder');

// ---- the test types ---------------------------------------------------------------------------
const psd = (freq_hz) => ({ freq_hz, kind: 'psd', psd_g2_hz: 1e-3, slope_db_oct: null, alarm_db: null, abort_db: null });
const LADDER = { mode: 'auto', levels: [{ db: -12, dwell_s: 5 }, { db: -6, dwell_s: 5 }, { db: 0, dwell_s: 0 }], full_level_s: 15 };
const CONTROL = { review_after_sysid: false, level_ramp_s: 1, shutdown_ramp_s: 1, max_lines_out: 60, pretest: { averages: 10, level_db: -20 } };
const RECORD = { article: 'Bracket' };
const TYPES = {
	random: {
		screen: 'random-screen',
		card: 'tab-control',
		key: 'hertzforge.acquire.setup.v1',
		draft: { title: 'Bracket Random', breakpoints: [psd(160), psd(1500)], alarm_db: [3, 3], abort_db: [9, 9], acquisition: { fs_hz: 4096, n_pts: 2048, n_avg: 16 }, schedule: LADDER, control: CONTROL, record: RECORD },
		startsAtLevel: true
	},
	mixed: {
		screen: 'mixed-screen',
		card: 'tab-schedule',
		key: 'hertzforge.acquire.mixed.setup.v1',
		draft: {
			title: 'Bracket Mixed Mode',
			floor: { breakpoints: [psd(160), psd(1500)], alarm_db: [3, 3], abort_db: [9, 9] },
			tones: [{ id: 't1', name: 'Tone 1', schedule: { kind: 'fixed', freq_hz: 500 }, amplitude: { by: 'constant', g: 1 }, alarm_db: [3, 3], abort_db: [9, 9] }],
			exclusion_hz: 16,
			acquisition: { fs_hz: 4096, n_pts: 2048, n_avg: 16 },
			schedule: LADDER,
			control: CONTROL,
			limits: { drive_vpk_ceiling: 8, drive_vpk_abort: 10 },
			record: RECORD
		},
		startsAtLevel: true
	},
	twr: {
		screen: 'twr-screen',
		card: 'tab-identification',
		key: 'hertzforge.acquire.twr.setup.v1',
		draft: {
			title: 'Bracket Replication',
			identification: { drive_vrms: 0.1, duration_s: 4, nfft: 2048, band_hz: [160, 1500], review: false },
			correction: { band_hz: [160, 1500] },
			schedule: { mode: 'auto', levels_db: [-12, -6, 0], gate_pct: 10 },
			run: { schedule: 'loop', count: 4 },
			limits: { drive_vpk_ceiling: 10 },
			record: RECORD
		},
		startsAtLevel: false
	}
};
const T = TYPES[TYPE];
const SHAKER = { name: 'Small shaker', manufacturer: '', model: '', notes: '', force_random: null, force_sine: null, force_shock: null, max_velocity_ips: { value: 100, basis: 'Peak' }, max_displacement_in_pp: { value: 1, basis: 'Peak' }, max_accel_bare_g: { value: 100, basis: 'Peak' }, armature_mass_lb: 1, overturning_moment_limit_lbf_in: null, custom: [] };
const FINDER = {
	key: 'hertzforge.acquire.model_finder.setup.v1',
	draft: {
		title: 'Bracket Model',
		identity: { design: 'Bracket', serial: 'SN 1' },
		drives: { 3: { ceiling_vrms: 5, peak_v: 10, abort_vrms: null, shaker_text: JSON.stringify(SHAKER), moving_mass_lb: 0 } },
		limits: { 2: 20 },
		estimation: { fs_hz: 4096, n_pts: 2048 },
		tests: [{ name: 'Qualification', source: 'profile', same: true, tables: { all: [psd(160), psd(1500)] }, held: null, path: '' }],
		levels: { ceiling_percent: 75, ladder_db: [-12, -6, 0], burst_frames: 32, growth_cap_db: 3, exposure_budget_s: 240 }
	}
};
if (!T) throw new Error(`--type is one of ${Object.keys(TYPES).join(', ')}`);
fs.mkdirSync(SHOTS, { recursive: true });
const DATA_ROOT = fs.mkdtempSync(path.join(os.tmpdir(), `hertzforge-e2e-${TYPE}-model-`));
// TWR's play takes seconds, so it runs in real time; the others at four times that.
const SPEED = TYPE === 'twr' ? '1' : '4';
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

/** The screen in both themes. */
async function shot(page, name) {
	await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
	for (const theme of ['dark', 'light']) {
		await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme);
		const file = path.join(SHOTS, `${TYPE}_${name}_${theme}.png`);
		await page.waitForTimeout(400);
		await page.screenshot({ path: file });
		shots.push(file);
		console.log(`      screenshot ${file}`);
	}
}

async function fill(locator, value) {
	await locator.fill(String(value));
	await locator.blur();
}

// ---- the structure, and the same with one resonance moved ---------------------------------------
function structure(name, second, noise_rms = 0.0005, softening = null) {
	const mode = (f_hz, drive_shape, output_shape, q = 25) => ({ f_hz, q, drive_shape, output_shape, response: 'acceleration' });
	const text = JSON.stringify({
		kind: 'modal',
		name,
		outputs: [1, 2].map((n) => ({ dof: `${n}X+`, quantity: 'acceleration', unit: 'g' })),
		drives: [{ dof: '5Z+', unit: 'V' }],
		modes: [mode(180, [1], [0.8, 0.5]), mode(second, [0.8], [0.7, -0.9]), mode(1100, [0.9], [-0.5, 1])],
		residual: [2, 1],
		noise_rms,
		...(softening ? { softening, discretization: { kind: 'fitted', band_hz: 1600 } } : {})
	});
	const file = path.join(DATA_ROOT, `${name}.json`);
	fs.writeFileSync(file, text);
	return { path: file, sha256: createHash('sha256').update(text).digest('hex') };
}

/** The stored model with a second level 6 dB under its own, as a model of several levels has. */
function withQuieterLevel(from, to) {
	const sha = (data) => `sha256:${createHash('sha256').update(data).digest('hex')}`;
	const bits = (n) => {
		const b = Buffer.alloc(8);
		b.writeDoubleBE(n + 0);
		return b.toString('hex');
	};
	const canonical = (v) => {
		if (Array.isArray(v)) return `[${v.map(canonical).join(',')}]`;
		if (typeof v === 'number') return `#${bits(v)}`;
		if (v === null || typeof v !== 'object') return JSON.stringify(v);
		return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonical(v[k])}`).join(',')}}`;
	};
	const header = JSON.parse(fs.readFileSync(path.join(from, 'model.json'), 'utf-8'));
	const parts = [fs.readFileSync(path.join(from, header.binary.file))];
	let at = parts[0].length;
	const level = structuredClone(header.levels[0]);
	for (const name of ['response', 'drive', 'cross']) {
		const block = level.random.matrices[name];
		const quiet = Buffer.from(parts[0].subarray(block.offset, block.offset + block.length));
		for (let i = 0; i < quiet.length; i += 8) quiet.writeDoubleLE(quiet.readDoubleLE(i) / 4, i);
		const gap = Buffer.alloc((8 - (at % 8)) % 8);
		parts.push(gap, quiet);
		block.offset = at + gap.length;
		at = block.offset + quiet.length;
	}
	level.reached.gauges = level.reached.gauges.map((g) => (g === null ? null : g / 2));
	level.reached.overall_db -= 20 * Math.log10(2);
	level.drive_rms_v = level.drive_rms_v.map((v) => v / 2);
	delete level.asked_db;
	header.levels.push(level);
	const binary = Buffer.concat(parts);
	header.binary.bytes = binary.length;
	header.binary.sha256 = sha(binary);
	delete header.content_hash;
	header.content_hash = sha(canonical(header));
	fs.mkdirSync(to);
	fs.writeFileSync(path.join(to, header.binary.file), binary);
	fs.writeFileSync(path.join(to, 'model.json'), JSON.stringify(header));
}

const row = (index, role, node, direction) => ({
	index,
	enabled: true,
	description: role === 'drive' ? 'Shaker' : `Gauge ${index}`,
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
const ROWS = [row(1, 'control', 1, 'X+'), row(2, TYPE === 'twr' || FROM_FINDER ? 'monitor' : 'control', 2, 'X+'), row(3, 'drive', 5, 'Z+')];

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
	await call('station.select', { kind: 'sim', simulator: { plant, speed: Number(SPEED) } });
	const { revision } = await call('channels.get');
	await call('channels.set', { revision, channels: ROWS });
	await call('session.release');
	ws.close();
}


/** Open a test type's screen in control of the station. */
async function openScreen(ctx, url, type = TYPE) {
	const p = await ctx.newPage();
	await p.goto(url);
	await until(p, 'the chooser', async () => (await attr(p, 'conn-control', 'data-status')) === 'open' && (await tid(p, 'test-type-chooser').isVisible()));
	await tid(p, `test-type-${type}`).click();
	await until(p, 'the screen', () => tid(p, 'claim').isVisible());
	await tid(p, 'claim').click();
	await until(p, 'control', async () => (await attr(p, 'session-role', 'data-role')) === 'controller');
	return p;
}

/** The setup section `id`. */
async function section(p, id) {
	if (!(await tid(p, id).isVisible())) await tid(p, 'flow-setup').click();
	await tid(p, id).click();
}

async function card(p) {
	await section(p, T.card);
	await tid(p, 'model-card').scrollIntoViewIfNeeded();
}

const run = (p) => attr(p, 'run-state', 'data-state');
const waiting = (p) => attr(p, 'model-check', 'data-waiting');
const top = (p, id) => tid(p, id).evaluate((el) => el.scrollIntoView({ block: 'start' }));

/** TWR replicates a record, which the draft cannot name before the service has read it. */
async function reference(p) {
	if (TYPE !== 'twr') return;
	const file = path.join(DATA_ROOT, 'references', 'bracket_transient.csv');
	fs.mkdirSync(path.dirname(file), { recursive: true });
	const tone = (t, f, tau, a) => a * Math.exp(-t / tau) * Math.sin(2 * Math.PI * f * t);
	const lines = Array.from({ length: 4096 }, (_, i) => i / 4096).map((s) => `${s},${tone(s, 330, 0.08, 0.6) + tone(s, 700, 0.05, 0.4)}`);
	fs.writeFileSync(file, ['time_s,accel_g', ...lines].join('\n'));
	await section(p, 'tab-reference');
	await tid(p, 'twr-ref-from-path').click();
	await fill(tid(p, 'twr-ref-path'), file);
	await tid(p, 'twr-ref-read').click();
	await until(p, 'the reference read', async () => (await attr(p, 'twr-ref-facts', 'data-sha'))?.length === 64, 30_000);
}

/** Proceed to Run with the setup applied. */
async function toRun(p) {
	if (await tid(p, 'proceed-to-run').isVisible()) await tid(p, 'proceed-to-run').click();
	else await tid(p, 'flow-run').click();
	// the last run stays on the page until a new one is asked for
	await until(p, 'the setup or the last run', async () => ['configured', 'finished'].includes(await run(p)), 30_000);
	if ((await run(p)) === 'finished') await tid(p, 'act-reset').click();
	await until(p, 'the setup applied', async () => (await run(p)) === 'configured', 30_000);
}

async function preview(p) {
	await tid(p, 'model-preview-go').click();
	await until(p, 'the preview', async () => (await tid(p, 'model-preview').isVisible()) && (await tid(p, 'model-preview-go').isEnabled()), 30_000);
}

async function untouched(p) {
	await tid(p, 'model-untouched').check({ force: true });
	await fill(tid(p, 'model-untouched-why'), 'Nothing was moved since the last run');
	await fill(tid(p, 'model-untouched-name'), 'Bench Script');
}

/** Load what is entered, and wait for the service's report of it in `mode`. */
async function load(p, mode) {
	await preview(p);
	await until(p, 'the load to be offered', () => tid(p, 'model-load').isEnabled(), 30_000);
	await tid(p, 'model-load').click();
	await until(p, 'the model loaded', async () => (await tid(p, 'model-report').isVisible()) && (await attr(p, 'model-report', 'data-stale')) === 'false' && (await text(p, 'model-report')).includes(`Mode${mode}`), 30_000);
}

/** Start, and wait for the hold the check is asked for at. */
async function startToCheck(p) {
	await toRun(p);
	await until(p, 'Start', () => tid(p, 'act-start').isEnabled(), 30_000);
	await tid(p, 'act-start').click();
	await until(p, 'the hold for the check', async () => (await tid(p, 'model-check').isVisible()) && (await run(p)) === 'review', 90_000);
}

/** Play the check of a run that then waits for a person: the reading stays on the screen. */
async function runCheck(p, ms = 120_000) {
	await tid(p, 'model-check-go').click();
	await until(p, 'the reading', async () => (await tid(p, 'model-check').isVisible()) && (await attr(p, 'model-check', 'data-verdict')) !== '', ms);
}

/** The check's page, which a check opens for itself. */
async function showCheck(p) {
	if (!(await tid(p, 'model-check').isVisible())) await tid(p, 'model-show-check').click();
}

/** A run that goes on with the model held, its burst over. A short one can be over before the screen is read. */
const goesOn = async (p) =>
	(await tid(p, 'model-run').isVisible()) && (await attr(p, 'model-run', 'data-held')) === 'true' && !/Last check\s*Playing/.test(await text(p, 'model-run')) && ['running', 'finished'].includes(await run(p));

/** The run is over, its last check with it. */
async function finished(p, ms = 240_000) {
	await until(p, 'the end', async () => (await run(p)) === 'finished', ms);
}

async function stop(p) {
	// a short run may be over before the button is reached
	if ((await run(p)) !== 'finished') await tid(p, 'act-stop').click({ timeout: 5_000 }).catch(async (e) => {
		if ((await run(p)) !== 'finished') throw e;
	});
	await finished(p, 90_000);
}

/** Ask the service on the page's own connection, past the screen; its refusal's reason. */
const ask = (p, method) =>
	p.evaluate(
		(m) =>
			new Promise((resolve) => {
				const ws = window.controlSocket;
				const id = 9_000_001;
				const read = (e) => {
					if (typeof e.data !== 'string') return;
					const v = JSON.parse(e.data);
					if (v.type !== 'response' || v.id !== id) return;
					ws.removeEventListener('message', read);
					resolve(v.error ? (v.error.reason ?? v.error.message) : 'taken');
				};
				ws.addEventListener('message', read);
				ws.send(JSON.stringify({ type: 'request', id, method: m, params: {} }));
			}),
		`${TYPE}.model.${method}`
	);

async function leave(p) {
	await tid(p, 'release').click();
	await until(p, 'the seat let go', async () => (await attr(p, 'session-role', 'data-role')) !== 'controller', 10_000);
	await p.close();
}

async function goOn(p, reason) {
	await tid(p, 'model-acknowledge').click();
	check('going on takes a name and a reason', !(await tid(p, 'model-reason-go').isEnabled()));
	check('the dialog says that the drive starts', /drive starts as soon as you confirm/i.test(await text(p, 'model-reason')), await text(p, 'model-reason-then'));
	await tid(p, 'model-reason-text').fill(reason);
	check('a reason nobody has put a name to is not sent', !(await tid(p, 'model-reason-go').isEnabled()) && /Give your name/.test(await text(p, 'model-reason-why')));
	await tid(p, 'model-reason-name').fill('...');
	await tid(p, 'model-reason-go').click();
	await until(p, 'the refusal', async () => /type your own name/.test(await text(p, 'model-reason')), 10_000);
	check('a name that cannot be read is refused in plain words, and the run still waits', (await waiting(p)) === 'acknowledge' && !/operator|no_name/.test(await text(p, 'model-reason')), await text(p, 'model-reason'));
	await shot(p, 'no_name');
	await tid(p, 'model-reason-name').fill('Bench Script');
	await shot(p, 'reason');
	await tid(p, 'model-reason-go').click();
	await until(p, 'the run going on', goesOn, 60_000);
}

// ---- the run ----------------------------------------------------------------------------------
console.log('building the control service (release)');
execFileSync('cargo', ['build', '--release', '-q', '-j', '4', '-p', 'sds-control', ...(SHIPPED ? ['--bin', 'sds-control'] : ['--example', 'stored_model_bench']), '--locked'], { cwd: ROOT, stdio: 'inherit' });
const servicePort = await freePort();
const shellPort = await freePort();
const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
const NAME = SHIPPED ? 'sds-control' : 'stored_model_bench';
const exe = path.join(TARGET, 'release', SHIPPED ? '' : 'examples', process.platform === 'win32' ? `${NAME}.exe` : NAME);
const service = start(NAME, exe, SHIPPED ? ['--simulate', '--port', String(servicePort)] : [String(servicePort), DATA_ROOT, SPEED], { env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } });
await waitFor('the control service', () => service.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
start('shell', process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(shellPort), '--strictPort'], {
	shell: process.platform === 'win32'
});
const URL_ = `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${servicePort}/&theme=light#acquire`;
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok, 60_000);
await station(servicePort, SHIPPED ? null : structure('bracket', 420));

// the browser HERTZFORGE_CHROME names, else the installed Chrome
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !HEADED });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 } });
await ctx.addInitScript(([key, draft]) => {
	if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(draft));
}, [T.key, T.draft]);
if (FROM_FINDER) await ctx.addInitScript(([key, draft]) => {
	if (!localStorage.getItem(key)) localStorage.setItem(key, JSON.stringify(draft));
}, [FINDER.key, FINDER.draft]);
// The page's connection to the control service, for a request the screen would not send.
await ctx.addInitScript((port) => {
	const send = WebSocket.prototype.send;
	WebSocket.prototype.send = function (data) {
		if (this.url.includes(`:${port}`)) window.controlSocket = this;
		return send.call(this, data);
	};
}, servicePort);
let failed = null;

const finderState = (p) => attr(p, 'mf-run', 'data-state');

/** Model Finder's screen with its setup sent and the run started, by hand as a person does. */
async function climb(p) {
	await until(p, 'a setup with nothing missing', async () => (await attr(p, 'mf-ready', 'data-ready')) === 'true', 60_000);
	await tid(p, 'proceed-to-run').click();
	await until(p, 'the setup or the last run', async () => ['configured', 'finished'].includes(await finderState(p)), 30_000);
	if ((await finderState(p)) === 'finished') await tid(p, 'act-reset').click();
	await until(p, 'Start', async () => (await finderState(p)) === 'configured' && (await tid(p, 'act-start').isEnabled()), 30_000);
	await tid(p, 'act-start').click();
}

/** A test type's start from the model Model Finder stored, and from a structure it was held on. */
async function fromModelFinder() {
	let f = await openScreen(ctx, URL_, 'model_finder');
	await climb(f);
	await until(f, 'the end of the climb', async () => (await finderState(f)) === 'finished', 300_000);
	check('Model Finder climbs to its ceiling and stores the model', (await attr(f, 'mf-end', 'data-outcome')) === 'completed', await text(f, 'mf-end'));
	const model = await text(f, 'mf-model-folder');
	const hash = await text(f, 'mf-model-hash');
	await leave(f);

	let a = await openScreen(ctx, URL_);
	await reference(a);
	await card(a);
	await tid(a, 'source-model').click();
	await fill(tid(a, 'model-path'), model);
	await preview(a);
	check('the preview is of that model, and says who made it', (await text(a, 'model-hash')) === hash && /Model Finder/.test(await text(a, 'model-made')), `${await text(a, 'model-made')}; ${await text(a, 'model-levels')}`);
	await top(a, 'model-card');
	await shot(a, 'finder_card');
	await tid(a, 'model-preview').scrollIntoViewIfNeeded();
	await shot(a, 'finder_preview');
	const mode = SHIPPED && TYPE === 'random' ? 'start_at_level' : 'step';
	await fill(tid(a, 'model-serial'), 'SN 1');
	await untouched(a);
	if (mode === 'start_at_level') {
		// it is offered once the service has compared the model with an applied setup nobody touched
		await tid(a, 'act-apply').click();
		await until(a, 'the setup applied', async () => !/Setup Not Applied/.test(await a.locator('body').innerText()), 30_000);
		await preview(a);
		await until(a, 'Start at Level to be offered', () => tid(a, 'model-mode-start_at_level').isEnabled(), 30_000);
	}
	await tid(a, `model-mode-${mode}`).click();
	await load(a, mode === 'step' ? 'Step' : 'Start at Level');
	check('it is the same unit on the same setup', /Same Setup/.test(await text(a, 'model-report')), await text(a, 'model-report'));
	await top(a, 'model-report');
	await shot(a, 'finder_loaded');
	await startToCheck(a);
	await shot(a, 'finder_check_hold');
	await tid(a, 'model-check-go').click();
	await until(a, 'the run going on', goesOn, 180_000);
	await showCheck(a);
	check('the same structure reads Current', (await attr(a, 'model-check', 'data-verdict')) === 'current', await text(a, 'model-message'));
	await shot(a, 'finder_check_current');
	await finished(a);
	check('the run completed from the model', (await attr(a, 'run-state', 'data-outcome')) === 'completed', await text(a, 'model-run'));
	await shot(a, 'finder_run_done');
	await leave(a);
	if (SHIPPED) return;

	await station(servicePort, structure('bracket-moves', 420, 0.0005, { modes: [0], reference_rms: [5e-8], fraction: 0.35 }));
	f = await openScreen(ctx, URL_, 'model_finder');
	await climb(f);
	await until(f, 'the hold', async () => (await finderState(f)) === 'held', 300_000);
	const what = await attr(f, 'mf-hold', 'data-what');
	await shot(f, 'finder_held');
	await tid(f, 'act-stop').click();
	await until(f, 'the end', async () => (await finderState(f)) === 'finished', 60_000);
	check('a climb stopped at its hold says that the hold stays open', /stays open/i.test(await text(f, 'mf-end')), `${what}: ${await text(f, 'mf-end')}`);
	await leave(f);

	await station(servicePort, structure('bracket-again', 420));
	a = await openScreen(ctx, URL_);
	await card(a);
	await toRun(a);
	check('Model Finder\'s hold is said beside Start', /Open Hold/.test(await text(a, 'model-beside-start')) && /Model Finder run held/.test(await text(a, 'model-beside-start')), await text(a, 'model-beside-start'));
	check('with a model chosen it is this run that stops for it', /the next run from a stored model on this setup stops for a person/.test(await text(a, 'model-beside-start')) && !/This run is not held/.test(await text(a, 'model-beside-start')));
	check('and is read whole in its narrow column', await tid(a, 'model-beside-start').evaluate((el) => el.scrollWidth <= el.clientWidth && el.getBoundingClientRect().right <= (el.parentElement?.getBoundingClientRect().right ?? 0) + 1));
	await shot(a, 'finder_beside_start');
	await card(a);
	await preview(a);
	check('the preview says whose hold is open', /Model Finder run held/.test(await text(a, 'model-preview-open-hold')), await text(a, 'model-preview-open-hold'));
	await tid(a, 'model-preview-open-hold').scrollIntoViewIfNeeded();
	await shot(a, 'finder_open_hold');
	await untouched(a);
	await load(a, 'Step');
	await startToCheck(a);
	await runCheck(a);
	check('a quiet reading is no answer to Model Finder\'s hold', (await waiting(a)) === 'acknowledge' && (await attr(a, 'model-check', 'data-verdict')) === 'current', await text(a, 'model-hold'));
	await shot(a, 'finder_earlier_hold');
	await goOn(a, 'The bracket was looked at and is sound');
	await showCheck(a);
	check('the reason is kept with the name of who gave it', /The bracket was looked at and is sound.*Bench Script/.test(await text(a, 'model-acknowledged')), await text(a, 'model-acknowledged'));
	check('what was said before the reason is told as past', /^Before the reason below was given:/.test(await text(a, 'model-message')), await text(a, 'model-message'));
	await shot(a, 'finder_acknowledged');
	await stop(a);
	await leave(a);

	f = await openScreen(ctx, URL_, 'model_finder');
	await climb(f);
	await until(f, 'the first survey or a hold', async () => (await finderState(f)) === 'held' || (await attr(f, 'mf-run', 'data-part')) === 'opening_survey_1', 60_000);
	check('Model Finder no longer holds for it', (await finderState(f)) === 'running', await finderState(f));
	await tid(f, 'act-abort').click();
	await until(f, 'the end', async () => (await finderState(f)) === 'finished', 30_000);
	await leave(f);
}

steps: try {
	if (FROM_FINDER) {
		await fromModelFinder();
		break steps;
	}
	// ---- 1: identify, and store the identification ------------------------------------------------
	let a = await openScreen(ctx, URL_);
	await reference(a);
	await card(a);
	check('the run identifies unless told otherwise', (await attr(a, 'source-identify', 'aria-checked')) === 'true' && !(await tid(a, 'model-fields').isVisible()));
	await shot(a, 'card_identify');
	// at the narrowest width a notice makes room for itself and lies over no tab
	// (the seat let go of past the screen, which then says that it lost it)
	await a.evaluate(() => window.controlSocket.send(JSON.stringify({ type: 'request', id: 9_000_002, method: 'session.release', params: {} })));
	await until(a, 'the notice of the lost seat', () => a.locator('.notices [data-testid="note"]').isVisible(), 10_000);
	await a.setViewportSize({ width: 1280, height: 800 });
	const covered = await a.locator('[role="tab"]').evaluateAll((tabs) =>
		tabs.filter((t) => {
			const { left, top, width, height } = t.getBoundingClientRect();
			return [0.1, 0.5, 0.9].some((x) => !t.contains(document.elementFromPoint(left + x * width, top + height / 2)));
		}).map((t) => t.textContent.trim())
	);
	check('a notice in the setup covers no tab at 1280', covered.length === 0, covered.join(', '));
	await a.setViewportSize({ width: 1440, height: 900 });
	await a.locator('.notices [data-testid="note"] button').click();
	await tid(a, 'claim').click();
	await until(a, 'control again', async () => (await attr(a, 'session-role', 'data-role')) === 'controller', 10_000);
	await toRun(a);
	await tid(a, 'act-start').click();
	await finished(a);
	check('a run with no model says nothing of one', !(await tid(a, 'model-run').isVisible()), await attr(a, 'run-state', 'data-outcome'));
	check('the first run completed', (await attr(a, 'run-state', 'data-outcome')) === 'completed');
	await tid(a, 'model-show-store').click();
	await fill(tid(a, 'model-store-path'), MODEL);
	await fill(tid(a, 'store-design'), 'Bracket');
	await fill(tid(a, 'store-serial'), 'SN 1');
	await tid(a, 'model-store-go').click();
	await until(a, 'the model stored', (p) => tid(p, 'model-stored').isVisible(), 30_000);
	const hash = await text(a, 'model-stored-hash');
	check('Store as a Model writes the folder and shows the hash in it', JSON.parse(fs.readFileSync(path.join(MODEL, 'model.json'), 'utf-8')).content_hash === hash, hash.slice(0, 20));
	await shot(a, 'store');

	// ---- 2: start from it on the same structure ---------------------------------------------------
	await card(a);
	await tid(a, 'source-model').click();
	await tid(a, 'model-recent').selectOption(MODEL);
	await until(a, 'the preview', (p) => tid(p, 'model-preview').isVisible(), 30_000);
	check('the model is picked from the recent ones and previewed', (await text(a, 'model-hash')) === hash && /Stored from a test, on the simulator/.test(await text(a, 'model-made')), await text(a, 'model-made'));
	check('Start at Level is there only where the test type has it', (await tid(a, 'model-mode-start_at_level').isVisible()) === T.startsAtLevel);
	check('Compare is chosen until a person chooses otherwise', (await attr(a, 'model-mode-compare', 'aria-checked')) === 'true');
	check('the cost of the burst stands above the modes', (await tid(a, 'model-source-burst').boundingBox()).y < (await tid(a, 'model-mode-step').boundingBox()).y, await text(a, 'model-source-burst'));
	await tid(a, 'model-mode-step').click();
	check('the setup lists the model as missing until it is loaded', /load the stored model/i.test(await text(a, 'flow-check')), await text(a, 'flow-check'));
	check('the card says what the start costs, with a burst and without', /\d/.test(await text(a, 'model-time-model')) && /\d/.test(await text(a, 'model-time-identify')), `${await text(a, 'model-time-identify')}; ${await text(a, 'model-time-model')}`);
	await top(a, 'model-card');
	await shot(a, 'card_model');
	await tid(a, 'model-time').scrollIntoViewIfNeeded();
	await shot(a, 'card_time');
	await load(a, 'Step');
	check('and from the model once it is loaded', await a.evaluate(() => !!document.activeElement?.closest('[data-testid="model-report"]')));
	check('a setup nobody declares untouched is re-mounted', (await attr(a, 'model-report', 'data-setup')) === 'remounted');
	await untouched(a);
	check('Start waits for a load when what is entered has changed', await tid(a, 'model-stale').isVisible());
	check('the check after the run is off until asked for', !(await tid(a, 'model-check-after').isChecked()));
	await tid(a, 'model-check-after').check({ force: true });
	await load(a, 'Step');
	check('declared untouched, the service calls the setup the same', (await attr(a, 'model-report', 'data-setup')) === 'same');
	await tid(a, 'model-report').scrollIntoViewIfNeeded();
	await shot(a, 'card_loaded');
	await startToCheck(a);
	check('the keyboard goes on from the hold', (await a.evaluate(() => document.activeElement?.id)) === 'mk-title');
	check('Proceed waits for the check', !(await tid(a, 'act-proceed').isEnabled()));
	check('no other line of the page calls it a review', !(await tid(a, 'review-proceed').isVisible()));
	check('the state says what the run holds for', /Holding for the Model Check/.test(await text(a, 'run-state')), await text(a, 'run-state'));
	await shot(a, 'check_hold');
	await tid(a, 'model-check-go').click();
	await until(a, 'the burst playing', () => tid(a, 'model-check-playing').isVisible(), 30_000);
	check('a playing burst says its part and the time left', /part \d of 4, .*\d s left/.test(await text(a, 'model-check-playing')), await text(a, 'model-check-playing'));
	await shot(a, 'check_playing');
	await until(a, 'the run going on', goesOn, 180_000);
	check('the plots come back as the run goes on', !(await tid(a, 'model-page').isVisible()), await text(a, 'model-run'));
	await shot(a, 'run_held');
	await showCheck(a);
	const verdict = await attr(a, 'model-check', 'data-verdict');
	check('the same structure reads Current', verdict === 'current', `${verdict}; ${await text(a, 'model-message')}`);
	await shot(a, 'check_current');
	await tid(a, 'model-page-close').click();
	await finished(a);
	check('the run completed from the model', (await attr(a, 'run-state', 'data-outcome')) === 'completed');
	await showCheck(a);
	check('the check after the run is there, with the one before it', (await tid(a, 'model-against-before').isVisible()) && (await tid(a, 'model-earlier').isVisible()), await text(a, 'model-message'));
	await shot(a, 'check_after');
	check('a run that held a model has nothing to store', !(await tid(a, 'model-show-store').isVisible()));

	// ---- 3: the next run takes that check in place of a burst ---------------------------------------
	await card(a);
	await untouched(a);
	await load(a, 'Step');
	await startToCheck(a);
	await tid(a, 'model-check-recent').click();
	await until(a, 'the run going on without a burst', goesOn, 20_000);
	await showCheck(a);
	check('the page says which check was taken', /No burst was played/.test(await text(a, 'model-relied-on')), await text(a, 'model-relied-on'));
	await shot(a, 'check_relied_on');
	await stop(a);
	await leave(a);

	// ---- 4: the same with a resonance moved ---------------------------------------------------------
	await station(servicePort, structure('bracket-moved', 445));
	a = await openScreen(ctx, URL_);
	await card(a);
	check('the choice of a model is kept, and the untouched statement is not', (await attr(a, 'source-model', 'aria-checked')) === 'true' && !(await tid(a, 'model-untouched').isChecked()));
	await untouched(a);
	await load(a, 'Step');
	await startToCheck(a);
	await runCheck(a);
	check('a moved resonance reads Changed, and the run waits for a person', (await attr(a, 'model-check', 'data-verdict')) === 'changed' && (await waiting(a)) === 'acknowledge' && (await run(a)) === 'review', await text(a, 'model-hold'));
	check('the verdict is a word and a shape', /Changed/.test(await text(a, 'model-verdict')) && (await tid(a, 'model-verdict').locator('[data-mark="fail"]').isVisible()));
	check('the state says it is held for a person', /Holding for a Person/.test(await text(a, 'run-state')), await text(a, 'run-state'));
	check('no other check is offered while a reason is awaited', !(await tid(a, 'model-check-go').isVisible()));
	check('stopping stands before going on', (await tid(a, 'model-stop').boundingBox()).x < (await tid(a, 'model-acknowledge').boundingBox()).x && (await tid(a, 'model-stop').boundingBox()).y < 900);
	const refused = await ask(a, 'check');
	check('and the service refuses one by name', refused === 'acknowledgment_awaited', refused);
	await shot(a, 'check_changed');
	await tid(a, 'model-acknowledge').click();
	await shot(a, 'acknowledge');
	await tid(a, 'model-reason-text').press('Escape');
	check('Escape leaves the dialog, and the run still waits', !(await tid(a, 'model-reason-text').isVisible()) && (await waiting(a)) === 'acknowledge');
	await stop(a);
	check('a run stopped at its check does not say it used the model', /ended before it used the model/.test(await text(a, 'model-run')) && /stays open/.test(await text(a, 'model-run')), await text(a, 'model-run'));
	await shot(a, 'stopped_at_hold');
	await leave(a);

	// ---- 5: nobody answered that hold, and the structure is as it was ---------------------------------
	await station(servicePort, structure('bracket-again', 420));
	a = await openScreen(ctx, URL_);
	await card(a);
	await toRun(a);
	check('a hold is said beside Start before a run is started', /Open Hold/.test(await text(a, 'model-beside-start')), await text(a, 'model-beside-start'));
	await shot(a, 'beside_start');
	await card(a);
	await preview(a);
	check('the preview says a hold is still open, by word and shape', /Open Hold/.test(await text(a, 'model-preview-open-hold')) && (await tid(a, 'model-preview-open-hold').locator('[data-mark="fail"]').isVisible()), await text(a, 'model-preview-open-hold'));
	await load(a, 'Step');
	await tid(a, 'model-loaded-open-hold').scrollIntoViewIfNeeded();
	await shot(a, 'card_open_hold');
	await startToCheck(a);
	await runCheck(a);
	check('a quiet reading is no answer to an earlier hold', (await waiting(a)) === 'acknowledge', await text(a, 'model-hold'));
	await shot(a, 'check_earlier_hold');
	await goOn(a, 'The mass was taken off again');
	await showCheck(a);
	check('the reason is kept with the run', (await text(a, 'model-acknowledged')).includes('The mass was taken off again'));
	await shot(a, 'acknowledged');
	await stop(a);

	// ---- 6: a model of several levels ---------------------------------------------------------------
	const several = path.join(DATA_ROOT, 'bracket-two-levels');
	withQuieterLevel(MODEL, several);
	await card(a);
	await fill(tid(a, 'model-path'), several);
	await preview(a);
	const levels = (await text(a, 'model-levels')).match(/-?\d+\.\d/g).map(Number);
	check('every level of the model is said, and the one that is read', levels.length === 3 && Math.abs(levels[0] - levels[1] - 6) < 0.2 && levels[2] === levels[0], await text(a, 'model-levels'));
	await tid(a, 'model-levels').scrollIntoViewIfNeeded();
	await shot(a, 'card_levels');
	await untouched(a);
	await tid(a, 'model-level-off').uncheck();
	await fill(tid(a, 'model-level'), String(levels[1]));
	await load(a, 'Step');
	const report = await text(a, 'model-report');
	check('the level asked for is the one that is read', report.includes(`Level 2 of 2, the nearest to ${levels[1]} dB`), report.match(/Level read.{0,40}/)?.[0]);
	await startToCheck(a);
	await tid(a, 'model-check-go').click();
	await until(a, 'the run going on from the quieter level', goesOn, 180_000);
	await showCheck(a);
	check('the same structure reads Current by its quieter level too', (await attr(a, 'model-check', 'data-verdict')) === 'current', await text(a, 'model-message'));
	await shot(a, 'check_quieter_level');
	await stop(a);
	await leave(a);

	// ---- 7: a response lost in noise ------------------------------------------------------------------
	await station(servicePort, structure('bracket-noisy', 420, 0.3));
	a = await openScreen(ctx, URL_);
	await card(a);
	await fill(tid(a, 'model-path'), MODEL);
	await tid(a, 'model-level-off').check();
	await untouched(a);
	await load(a, 'Step');
	await startToCheck(a);
	// It is played once more before the run holds.
	await runCheck(a, 300_000);
	check('a burst lost in noise is Not Judged, by word and shape', (await attr(a, 'model-check', 'data-verdict')) === 'not_judged_burst' && /Not Judged \(Burst\)/.test(await text(a, 'model-verdict')), `${await text(a, 'model-verdict')}: ${await text(a, 'model-message')}`);
	check('and nothing starts from the model', ['check', 'identify'].includes(await waiting(a)) && (await run(a)) === 'review', await waiting(a));
	await shot(a, 'check_not_judged');
	await stop(a);
	await leave(a);

	// ---- 8: a person goes on past a change, which is still there after the run --------------------------
	await station(servicePort, structure('bracket-moved-again', 445));
	a = await openScreen(ctx, URL_);
	await card(a);
	await untouched(a);
	await tid(a, 'model-check-after').check({ force: true });
	await load(a, 'Step');
	await startToCheck(a);
	await runCheck(a);
	await goOn(a, 'The added mass is meant to be there');
	await finished(a);
	await showCheck(a);
	check('the check after the run reads Changed against the model', (await attr(a, 'model-check', 'data-verdict')) === 'changed' && (await tid(a, 'model-against-before').isVisible()), `${await text(a, 'model-verdict')}: ${await text(a, 'model-message')}; ${await text(a, 'model-against-before')}`);
	check('and the run that was finished is not held by it', !(await tid(a, 'model-acknowledge').isVisible()) && (await run(a)) === 'finished');
	await shot(a, 'check_after_changed');
	await leave(a);
} catch (e) {
	failed = e;
	console.error(e);
	try {
		const p = ctx.pages().at(-1);
		if (p) await p.screenshot({ path: path.join(SHOTS, `${TYPE}_failure.png`) });
	} catch {
		/* no page */
	}
} finally {
	await browser.close();
	stopAll();
	fs.rmSync(DATA_ROOT, { recursive: true, force: true });
}

console.log(`\n${results.filter((r) => r.ok).length} of ${results.length} checks passed; ${shots.length} screenshots`);
if (failed) {
	console.log('stopped before the end: the checks after this one were not made');
	process.exit(1);
}
