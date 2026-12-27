// MIMO TWR against the real control service on the simulator, its setup saved and opened again,
// and the finished run opened in the analysis side, driven through the installed Chrome the way an
// operator drives them, every check made on what the screen shows and on the run folder the run
// left.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/mimo_twr_sim.mjs [--exe <sds-control>] [--python <python with hertzforge>]
//                                       [--data <dir>] [--shots <dir>] [--headed] [--abort-key]
//
// Without `--exe` it builds `sds-control` (release) and runs that. It starts the control service
// (loopback, a free port, its data folder `--data`, else a new temporary folder), the analysis
// service and the shell's dev server, and stops all three. Not part of `npm --prefix ui test`.
//
// While MIMO TWR's card is marked as coming, the chooser offers no way into it; this flow then
// serves the chooser's list with MIMO TWR ready, by rewriting that one module as the dev server
// sends it to this browser (as mimo_twr_mock.mjs does). Once the card is ready the rewrite changes
// nothing.
//
// 0. A reference set for four controls (8,192 Hz, 1.5 s of random in 10 to 2,000 Hz, 1 g rms) is
//    written to a folder of its own, and the channel table is set over the wire: controls 1 to 4,
//    drives 5 to 8, the simulator's linear 4 by 4 plate.
// 1. MIMO TWR is chosen in the chooser and takes control. Configure: the simulator's MIMO TWR
//    structure is picked from its list (the linear 4 by 4) and put in use with the station.
//    Channels: each drive's ceiling, the run record's operator and article. Reference: the set
//    imported by its path, its rate and length stated. Ladder: two rungs, -6 and 0 dB.
// 2. Start identifies; the review shows the prediction; Proceed; the run climbs and completes.
// 3. The run folder is complete and simulated, names the structure with its own parameters, keeps
//    the operator and the article, and ends at the time on the station; Open in Analysis opens the
//    project with the objects docs/run-folder.md says a MIMO TWR run saves.
// 4. Back in Acquire, with that project open: Save Setup puts the setup into the project; the
//    rungs are changed; Open Setup gives the saved rungs back; Open Setup From Run gives the
//    run's own rungs back.
// 5. The manual ladder on the same plate (rungs -12, -6 and 0 dB): the operator iterates until the
//    first rung passes, goes up a rung, then Rung Down takes the run back to the first rung between
//    plays. The plots on the Controls, Errors and Drives pages are drawn, not empty. Stop ends the
//    run.
// 6. A tall structure, 6 controls by 3 drives (the table set over the wire again while the screen
//    has released control): Start identifies and the prediction holds before anything plays at a
//    rung; each held control's card shows what is out of reach (its unreachable part and its untrusted
//    share together, with the two beside it), its gate is widened past that (at most 100 %), the hold
//    is resolved, the prediction states each widened gate, and the run completes.
//
// Screenshots (1,440 by 1,000): `mimo_twr_sim_<name>.png`.

import { chromium } from 'playwright-core';
import { execFileSync, spawn } from 'node:child_process';
import crypto from 'node:crypto';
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
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-mimo-twr-sim'));
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const HEADED = args.includes('--headed');
/** Press the abort key the screen shows, once the run is under way, check it, and stop there. */
const ABORT_KEY = args.includes('--abort-key');
fs.mkdirSync(SHOTS, { recursive: true });
const DATA_ROOT = flag('--data') ? path.resolve(flag('--data')) : fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-mtwr-data-'));
fs.mkdirSync(DATA_ROOT, { recursive: true });
const STRUCTURE = 'twr-linear-4x4';
const SETUP_NAME = 'Plate replication';
const RECORD = { operator: 'Bench operator', article: 'Four-shaker plate' };
const OBJECTS = ['Channel Table', 'Specification', 'identification_frf', 'identification_coherence', 'Run Record'];
/** The streams, one record per shot: the identification's probe and estimate, then each play from 1. */
const SHOTS_OF = (plays) => ['inputs', 'drives'].flatMap((s) => [`${s} probe`, `${s} estimate`, ...Array.from({ length: plays }, (_, k) => `${s} play ${k + 1}`)]);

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

const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok, detail });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
	if (!ok) throw new Error(`check failed: ${name} ${detail}`);
}

const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();
const attr = (page, id, name) => tid(page, id).getAttribute(name);
const text = async (page, id) => ((await tid(page, id).textContent()) ?? '').replace(/\s+/g, ' ').trim();
const until = (page, what, fn, ms) => waitFor(what, () => fn(page), ms);
const runState = (page) => attr(page, 'mtwr-run-view', 'data-state');

async function shot(page, name) {
	const file = path.join(SHOTS, `mimo_twr_sim_${name}.png`);
	await page.evaluate(() => document.activeElement instanceof HTMLElement && document.activeElement.blur());
	// A note stays until it is dismissed; it would cover the plots in the picture.
	const note = page.locator('[data-testid="note"] button[aria-label="Dismiss"]');
	if (await note.count()) await note.first().click().catch(() => {});
	await page.waitForTimeout(300);
	await page.screenshot({ path: file });
	console.log(`      screenshot ${file}`);
}

async function fill(page, selector, value) {
	const l = page.locator(selector).first();
	await l.fill(String(value));
	await l.blur();
}

async function section(page, id) {
	if ((await attr(page, 'flow-setup', 'aria-current')) !== 'step' || !(await tid(page, `tab-${id}`).isVisible())) await tid(page, 'flow-setup').click();
	await tid(page, `tab-${id}`).click();
}

/**
 * A reference set in the control service's own format (sds_control::mimo_twr::reference): the
 * side file `reference_set.json` and `reference_set.bin`, an 8-byte mark then f64 frames, column
 * after column within each frame. Each column is 160 tones over the band at random phases, faded
 * in and out, without its mean, at 1 g rms.
 */
function writeReference(dir, fs_hz, nCols) {
	const N = 12_288;
	let st = 0x2545f4914f6cdd1dn;
	const next = () => {
		st ^= (st << 13n) & 0xffffffffffffffffn;
		st ^= st >> 7n;
		st ^= (st << 17n) & 0xffffffffffffffffn;
		return Number(st >> 11n) / 2 ** 53;
	};
	const cols = [];
	for (let c = 0; c < nCols; c++) {
		const tones = Array.from({ length: 160 }, (_, k) => [10 + (1990 * (k + 0.5)) / 160, 2 * Math.PI * next()]);
		const x = new Float64Array(N);
		for (let i = 0; i < N; i++) {
			const t = i / fs_hz;
			let v = 0;
			for (const [f, p] of tones) v += Math.sin(2 * Math.PI * f * t + p);
			x[i] = v;
		}
		const fade = Math.floor(0.05 * fs_hz);
		for (let i = 0; i < fade; i++) {
			const w = 0.5 - 0.5 * Math.cos((Math.PI * i) / fade);
			x[i] *= w;
			x[N - 1 - i] *= w;
		}
		x[0] = 0;
		x[N - 1] = 0;
		const m = x.reduce((a, b) => a + b, 0) / N;
		const r = Math.sqrt(x.reduce((a, b) => a + (b - m) * (b - m), 0) / N);
		cols.push(x.map((v) => (v - m) / r));
	}
	const body = Buffer.alloc(8 + 8 * N * nCols);
	Buffer.from('HFTWR01\0', 'latin1').copy(body, 0);
	for (let k = 0; k < N; k++) for (let c = 0; c < nCols; c++) body.writeDoubleLE(cols[c][k], 8 + 8 * (k * nCols + c));
	const sha = crypto.createHash('sha256').update(body).digest('hex');
	fs.mkdirSync(dir, { recursive: true });
	fs.writeFileSync(path.join(dir, 'reference_set.bin'), body);
	const side = {
		format: 'hertzforge-twr-reference', version: 1, rate_hz: fs_hz, frames: N,
		columns: cols.map((_, c) => ({ name: `Control ${c + 1}`, unit: 'g' })),
		segment: null, conditioning: {}, sha256: sha, sources: [], notes: [], tool: 'mimo_twr_sim.mjs', created_utc: new Date().toISOString()
	};
	fs.writeFileSync(path.join(dir, 'reference_set.json'), JSON.stringify(side, null, 2));
	return { frames: N, sha };
}

/**
 * The channel table over the wire: `nc` controls, then `nd` drives, on the simulator (with its MIMO
 * TWR structure when `structure` is given).
 */
async function setTable(url, nc = 4, nd = 4, structure = null) {
	const ws = new WebSocket(url);
	const replies = new Map();
	let next = 1;
	await new Promise((resolve, reject) => {
		ws.onopen = resolve;
		ws.onerror = reject;
	});
	ws.onmessage = (m) => {
		if (typeof m.data !== 'string') return;
		const v = JSON.parse(m.data);
		if (v.type === 'response') replies.get(v.id)?.(v);
	};
	const call = (method, params = {}) =>
		new Promise((resolve, reject) => {
			const id = next++;
			replies.set(id, (v) => (v.error ? reject(new Error(`${method}: ${JSON.stringify(v.error)}`)) : resolve(v.result)));
			ws.send(JSON.stringify({ type: 'request', id, method, params }));
		});
	await call('session.claim', { name: 'Table' });
	await call('station.select', structure ? { kind: 'sim', simulator: { twr_structure: structure } } : { kind: 'sim' });
	const { revision } = await call('channels.get');
	const row = (index, role) => ({
		index, enabled: true, description: role === 'drive' ? `Shaker ${index - nc}` : `Plate ${index}`, role, physical: null,
		interface: 'single_ended', iepe_bias_v: null, units: role === 'drive' ? 'V' : 'g', sensitivity_mv_per_eu: 1000,
		range_max: role === 'drive' ? 10 : 1000, polarity: 'positive', control_group: null,
		abort: { accel_g: null, velocity_ips: null, displacement_mil: null }
	});
	const ids = (from, n) => Array.from({ length: n }, (_, k) => from + k);
	await call('channels.set', { revision, channels: ids(1, nc).map((i) => row(i, 'control')).concat(ids(nc + 1, nd).map((i) => row(i, 'drive'))) });
	await call('session.release');
	ws.close();
}

/** Serve the chooser's list with MIMO TWR ready, for this context only. */
async function offerCard(context) {
	await context.route(/\/src\/lib\/acquire\/testTypes\.svelte\.ts/, async (route) => {
		const res = await route.fetch();
		const body = (await res.text()).replace(/(id: ["']mimo_twr["'][^}]*?ready: )false/, '$1true');
		await route.fulfill({ response: res, body });
	});
}

// ---- the reference set and the services ---------------------------------------------------------
const REF_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-mtwr-ref-'));
const REF = writeReference(REF_DIR, 8192, 4);
const TALL_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-mtwr-ref-'));
const TALL = writeReference(TALL_DIR, 8192, 6);
let exe = flag('--exe');
if (!exe) {
	console.log('building the control service (release)');
	execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
	const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
	exe = path.join(TARGET, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
}
const [controlPort, analysisPort, shellPort] = [await freePort(), await freePort(), await freePort()];
const control = start('sds-control', exe, ['--port', String(controlPort)], { env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } });
await waitFor('the control service', () => control.log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
start('analysis', PYTHON, ['-m', 'hertzforge', 'serve', '--port', String(analysisPort)]);
await waitFor('the analysis service', () => new Promise((resolve) => {
	const s = net.connect(analysisPort, '127.0.0.1', () => {
		s.end();
		resolve(true);
	});
	s.on('error', () => resolve(false));
}), 60_000);
start('shell', process.platform === 'win32' ? 'npm.cmd' : 'npm', ['--prefix', 'ui', 'run', 'dev', '--', '--port', String(shellPort), '--strictPort'], { shell: process.platform === 'win32' });
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok, 60_000);
await setTable(`ws://127.0.0.1:${controlPort}/`);
const URL_ = `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${controlPort}/&analysis=ws://127.0.0.1:${analysisPort}/&theme=light#acquire`;

// the browser HERTZFORGE_CHROME names, else the installed Chrome
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !HEADED });
let failed = null;
let page = null;
try {
	const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
	await offerCard(ctx);
	const a = (page = await ctx.newPage());
	a.on('pageerror', (e) => console.log(`      page error: ${e.message}`));
	// ---- 1. the station, the setup -------------------------------------------------------------------
	await a.goto(URL_);
	await until(a, 'the chooser', async (p) => (await attr(p, 'conn-control', 'data-status')) === 'open' && (await tid(p, 'test-type-chooser').isVisible()));
	await tid(a, 'test-type-mimo_twr').click();
	await until(a, 'the MIMO TWR screen', async (p) => tid(p, 'mimo-twr-screen').isVisible());
	await tid(a, 'claim').click();
	await until(a, 'control', async (p) => (await attr(p, 'session-role', 'data-role')) === 'controller');
	await tid(a, 'configure-open').click();
	await until(a, 'the station screen', async (p) => tid(p, 'configure-screen').isVisible());
	const offered = await a.locator('[data-testid="model-twr_structure"] option').evaluateAll((els) => els.map((e) => e.value).filter(Boolean));
	check('the simulator lists its MIMO TWR structures', offered.includes(STRUCTURE) && offered.length >= 8, offered.join(', '));
	await tid(a, 'model-twr_structure').selectOption(STRUCTURE);
	await shot(a, 'structure');
	await tid(a, 'station-use').click();
	await until(a, 'the structure in use', async (p) => (await tid(p, 'station-use').isDisabled().catch(() => true)) || !(await tid(p, 'station-use').isVisible()), 20_000).catch(() => {});
	await tid(a, 'configure-back').click();
	await until(a, 'the MIMO TWR screen again', async (p) => tid(p, 'mimo-twr-screen').isVisible());

	await section(a, 'channels');
	await until(a, 'the drives', async (p) => (await p.locator('[data-testid^="mtwr-drive-ceiling-"]').count()) === 4, 20_000);
	check('the run has 4 controls and 4 drives from the table', (await a.locator('[data-testid^="mtwr-weight-"]').count()) === 4);
	for (let i = 0; i < 4; i++) await fill(a, `[data-testid="mtwr-drive-ceiling-${i}"]`, 10);
	await shot(a, 'channels');
	await section(a, 'record');
	check('the setup offers the run record\'s operator and article', (await tid(a, 'rec-operator').isVisible()) && (await tid(a, 'rec-article').isVisible()));
	await fill(a, '[data-testid="rec-operator"]', RECORD.operator);
	await fill(a, '[data-testid="rec-article"]', RECORD.article);
	await shot(a, 'record');
	await section(a, 'reference');
	await tid(a, 'mtwr-ref-path').fill(REF_DIR);
	await tid(a, 'mtwr-ref-import').click();
	await until(a, 'the set imported', async (p) => tid(p, 'mtwr-ref-facts').isVisible(), 30_000);
	const facts = await text(a, 'mtwr-ref-facts');
	check("the set states its rate and length", /8192 Hz/.test(facts) && new RegExp(`${REF.frames} frames`).test(facts), facts);
	// The columns' names fit no channel of the table by name, so each is given its control by hand.
	for (let i = 0; i < 4; i++) await a.locator('[data-testid="mtwr-columns"] tbody tr').nth(i).locator('select').selectOption(String(i + 1));
	check('no control is left without its column', !/No column/.test(await text(a, 'mtwr-feeds')), await text(a, 'mtwr-feeds'));
	await shot(a, 'reference');
	await section(a, 'ladder');
	await fill(a, '[data-testid="mtwr-rungs"]', '-6, 0');
	await until(a, 'the setup checked clean by the control service', async (p) => (await attr(p, 'mtwr-ready', 'data-ready')) === 'true', 60_000);
	await shot(a, 'setup');

	// ---- 2. identification, the review, the run ---------------------------------------------------
	await tid(a, 'proceed-to-run').click();
	await until(a, 'the setup applied', async (p) => (await attr(p, 'flow-run', 'aria-current')) === 'step', 30_000);
	await tid(a, 'act-start').click();
	await until(a, 'the review', async (p) => ['review', 'held'].includes(await runState(p)), 300_000);
	check('the linear plate is not held by its prediction', (await runState(a)) === 'review', await runState(a));
	await shot(a, 'review');
	await tid(a, 'review-proceed').click();
	await until(a, 'the run finished', async (p) => (await runState(p)) === 'finished', 600_000);
	const outcome = await attr(a, 'run-end', 'data-outcome');
	check('the run completes', outcome === 'completed', `${outcome}: ${await text(a, 'run-end')}`);
	const played = Number(await attr(a, 'mtwr-run-view', 'data-plays'));
	check('the run played', played >= 2, String(played));
	await shot(a, 'finished');

	// ---- 3. the run folder and Open in Analysis -------------------------------------------------------
	await until(a, 'the end line', async (p) => /^Recorded in/.test(await text(p, 'record-line')), 30_000);
	const folder = await text(a, 'record-path');
	const manifest = JSON.parse(fs.readFileSync(path.join(folder, 'run.json'), 'utf8'));
	check('run.json says the run is complete and simulated', manifest.complete === true && manifest.source === 'SIM' && manifest.test === 'mimo_twr', JSON.stringify({ complete: manifest.complete, source: manifest.source, test: manifest.test }));
	check('run.json names the structure', manifest.sim?.structure === STRUCTURE, JSON.stringify(manifest.sim));
	check('run.json keeps the operator and the article', manifest.operator === RECORD.operator && manifest.article === RECORD.article, JSON.stringify({ operator: manifest.operator, article: manifest.article }));
	const sp = manifest.sim?.parameters ?? {};
	check("run.json states the structure's parameters, not the resonator bank's", sp.full_level_g_rms > 0 && sp.drives === 4 && !('resonances' in sp) && !('feedthrough' in sp), JSON.stringify(sp));
	const ended = JSON.parse(fs.readFileSync(path.join(folder, 'end.json'), 'utf8'));
	const onStation = ended.station_frames / 8192;
	check("the end's time is the time on the station", Math.abs(ended.end.at_s - onStation) < 1e-3 && ended.end.at_s > 10, `${ended.end.at_s} s, ${onStation} s on the station, ${ended.summary?.elapsed_s} s of wall time`);
	await tid(a, 'act-open-analysis').click();
	await until(a, 'the project tree in Analysis', async (p) => tid(p, 'project-tree').isVisible(), 180_000);
	await a.waitForTimeout(800);
	const names = await a.locator('[data-testid="project-tree"] [data-testid^="object-"]').evaluateAll((els) => els.map((e) => e.dataset.testid.slice('object-'.length)));
	await shot(a, 'in_analysis');
	// Plays of one length are one history (`inputs play`), plays that differ each their own.
	const saved = (n) => names.includes(n) || (/ play \d+$/.test(n) && names.includes(n.replace(/ \d+$/, '')));
	const missing = [...OBJECTS, ...SHOTS_OF(played)].filter((n) => !saved(n));
	check('the finished run opens in the analysis side with what the run saves', missing.length === 0, `listed: ${names.join(', ')}${missing.length ? `; missing: ${missing.join(', ')}` : ''}`);

	// ---- 4. the setup saved, opened again, and opened from the run ------------------------------------
	await tid(a, 'rail-acquire').click();
	await until(a, 'the MIMO TWR screen', async (p) => tid(p, 'mimo-twr-screen').isVisible(), 20_000);
	await tid(a, 'act-reset').click().catch(() => {});
	await section(a, 'ladder');
	const rungs = async () => (await tid(a, 'mtwr-rungs').inputValue()).replace(/\s+/g, '');
	check('the draft holds the run\'s rungs', (await rungs()) === '-6,0', await rungs());
	await tid(a, 'setup-save').click();
	await fill(a, '[data-testid="setup-save-name"]', SETUP_NAME);
	await tid(a, 'setup-save-go').click();
	await until(a, 'the setup saved', async (p) => /saved|Plate replication/i.test(await text(p, 'setup-origin')), 30_000);
	check('Save Setup puts the setup into the project', true, await text(a, 'setup-origin'));
	await fill(a, '[data-testid="mtwr-rungs"]', '-12, -6, 0');
	check('the rungs change in the draft', (await rungs()) === '-12,-6,0', await rungs());
	const openInto = async (button, item, name) => {
		await tid(a, button).click();
		await until(a, 'the list', async (p) => (await p.locator(`[data-testid="${item}"]`).count()) > 0, 30_000);
		const it = name ? a.locator(`[data-testid="${item}"]`, { hasText: name }).first() : a.locator(`[data-testid="${item}"]`).first();
		await it.click();
		await a.waitForTimeout(500);
		if (await tid(a, 'setup-pending-open').isVisible().catch(() => false)) await tid(a, 'setup-pending-open').click();
		await section(a, 'ladder');
	};
	await openInto('setup-open', 'setup-open-item', SETUP_NAME);
	await until(a, 'the saved rungs', async () => (await rungs()) === '-6,0', 20_000);
	check('Open Setup gives the saved setup back', true, await text(a, 'setup-origin'));
	await shot(a, 'setup_opened');
	await fill(a, '[data-testid="mtwr-rungs"]', '-12, -6, 0');
	await openInto('setup-open-run', 'setup-open-run-item', null);
	await until(a, 'the run\'s rungs', async () => (await rungs()) === '-6,0', 20_000);
	check('Open Setup From Run gives the run\'s setup back', true, await text(a, 'setup-origin'));
	await shot(a, 'setup_from_run');

	// ---- 5. the manual ladder: up after a pass, then Rung Down between plays ---------------------
	const ownOn = async (p, id) => (await tid(p, id).count()) > 0 && (await attr(p, id, 'aria-disabled')) === 'false';
	await fill(a, '[data-testid="mtwr-rungs"]', '-12, -6, 0');
	await tid(a, 'mtwr-mode').getByRole('radio', { name: 'Manual', exact: true }).click();
	await until(a, 'the manual setup checked clean', async (p) => (await attr(p, 'mtwr-ready', 'data-ready')) === 'true', 60_000);
	await tid(a, 'proceed-to-run').click();
	await until(a, 'the setup applied', async (p) => (await attr(p, 'flow-run', 'aria-current')) === 'step', 30_000);
	await tid(a, 'act-start').click();
	await until(a, 'the review', async (p) => (await runState(p)) === 'review', 300_000);
	await tid(a, 'review-proceed').click();
	await until(a, 'the manual run running', async (p) => (await runState(p)) === 'running', 60_000);
	let wentUp = false;
	for (let k = 0; k < 8 && !wentUp; k++) {
		await until(a, 'the play judged', async (p) => (await runState(p)) !== 'running' || (await ownOn(p, 'act-iterate')), 120_000);
		if ((await runState(a)) !== 'running') break;
		if (await ownOn(a, 'act-level-up')) {
			await tid(a, 'act-level-up').click();
			wentUp = true;
		} else await tid(a, 'act-iterate').click();
	}
	if (wentUp) await until(a, 'the second rung', async (p) => /^2 of 3/.test(await text(p, 'run-rung')), 20_000);
	check('the first rung passes and the operator goes up a rung', wentUp, `${await runState(a)}; ${await text(a, 'run-rung')}`);
	await until(a, 'Rung Down offered', async (p) => ownOn(p, 'act-level-down'), 20_000);
	await shot(a, 'manual_second_rung');
	await tid(a, 'act-level-down').click();
	await until(a, 'the first rung again', async (p) => /^1 of 3/.test(await text(p, 'run-rung')), 20_000);
	check('Rung Down takes the run back to the first rung between plays', /^1 of 3, -12 dB/.test(await text(a, 'run-rung')), await text(a, 'run-rung'));
	check('Rung Down is not offered at the first rung', (await attr(a, 'act-level-down', 'aria-disabled')) === 'true');
	const plotsDrawn = async (p) =>
		p.locator('[data-testid="page-view"] [data-testid="plot-body"]').evaluateAll((els) =>
			els.map((e) => ({ q: e.dataset.quantity, drawn: !e.querySelector('p.empty') && e.querySelectorAll('[data-testid="plot-pane"], .tables > *').length > 0 }))
		);
	const drawnOn = [];
	for (const name of ['Controls', 'Errors', 'Drives']) {
		await a.locator('[data-testid="page-tabs"]').getByRole('tab', { name, exact: true }).click();
		await until(a, `the ${name} plots drawn`, async (p) => (await plotsDrawn(p)).every((x) => x.drawn), 30_000).catch(() => {});
		for (const x of await plotsDrawn(a)) drawnOn.push(`${name}/${x.q}:${x.drawn ? 'drawn' : 'empty'}`);
	}
	check("the run's plots are drawn, not empty", drawnOn.length >= 3 && drawnOn.every((x) => x.endsWith(':drawn')), drawnOn.join(', '));
	await a.locator('[data-testid="page-tabs"]').getByRole('tab', { name: 'Controls', exact: true }).click();
	await shot(a, 'manual_rung_down');
	if (ABORT_KEY) {
		await a.keyboard.press('Control+Period');
		await until(a, 'the abort by the key', async (p) => (await runState(p)) === 'finished', 30_000);
		const by = (await attr(a, 'run-state', 'data-outcome')) ?? (await attr(a, 'run-end', 'data-outcome'));
		check('the abort key ends the run at once', by === 'operator_abort', by);
		throw null;
	}
	await tid(a, 'act-stop').click();
	await until(a, 'the stop', async (p) => (await runState(p)) === 'finished', 120_000);
	const stopped = await attr(a, 'run-end', 'data-outcome');
	check('Stop ends the manual run under its own outcome', stopped === 'operator_stop', `${stopped}: ${await text(a, 'run-end')}`);

	// ---- 6. a tall structure: held before any rung plays, each gate widened -----------------------
	await tid(a, 'act-reset').click().catch(() => {});
	await tid(a, 'release').click();
	await until(a, 'control released', async (p) => (await attr(p, 'session-role', 'data-role')) !== 'controller', 20_000);
	await setTable(`ws://127.0.0.1:${controlPort}/`, 6, 3, 'twr-tall-6x3');
	await tid(a, 'claim').click();
	await until(a, 'control again', async (p) => (await attr(p, 'session-role', 'data-role')) === 'controller', 20_000);
	await section(a, 'channels');
	await until(a, 'the three drives', async (p) => (await p.locator('[data-testid^="mtwr-drive-ceiling-"]').count()) === 3, 30_000);
	check('the run has 6 controls and 3 drives from the table', (await a.locator('[data-testid^="mtwr-weight-"]').count()) === 6);
	for (let i = 0; i < 3; i++) await fill(a, `[data-testid="mtwr-drive-ceiling-${i}"]`, 10);
	await section(a, 'reference');
	await tid(a, 'mtwr-ref-path').fill(TALL_DIR);
	await tid(a, 'mtwr-ref-import').click();
	await until(a, 'the tall set imported', async (p) => (await text(p, 'mtwr-ref-facts')).includes(TALL.sha.slice(0, 12)), 30_000);
	for (let i = 0; i < 6; i++) await a.locator('[data-testid="mtwr-columns"] tbody tr').nth(i).locator('select').selectOption(String(i + 1));
	await section(a, 'ladder');
	await fill(a, '[data-testid="mtwr-rungs"]', '-6, 0');
	await tid(a, 'mtwr-mode').getByRole('radio', { name: 'Automatic', exact: true }).click();
	await until(a, 'the tall setup checked clean', async (p) => (await attr(p, 'mtwr-ready', 'data-ready')) === 'true', 60_000);
	await tid(a, 'proceed-to-run').click();
	await until(a, 'the setup applied', async (p) => (await attr(p, 'flow-run', 'aria-current')) === 'step', 30_000);
	await tid(a, 'act-start').click();
	await until(a, 'the prediction', async (p) => ['review', 'held'].includes(await runState(p)), 300_000);
	check('the tall structure is held by its prediction before any rung plays', (await runState(a)) === 'held' && /^0,/.test(await text(a, 'run-plays')), `${await runState(a)}; plays ${await text(a, 'run-plays')}`);
	const held = await a.locator('[data-testid^="mtwr-hold-"][data-testid$="-widen"]').evaluateAll((els) => els.map((e) => e.dataset.testid.replace('mtwr-hold-', '').replace('-widen', '')));
	check('the hold names the controls out of reach', held.length >= 1, held.join(', '));
	await shot(a, 'tall_held');
	const widened = {};
	for (const ch of held) {
		const line = await text(a, `mtwr-hold-${ch}`);
		const un = Number(/([\d.]+) % of its rms out of reach/.exec(line)?.[1]);
		// The card holds on the two parts together, the root of the sum of their squares, as the engine does.
		const [, part, unseen] = /([\d.]+) % unreachable on the trusted lines and ([\d.]+) % the identification cannot see/.exec(line) ?? [];
		check(`control ${ch}'s card shows what is out of reach with its two parts`, Number.isFinite(un) && Math.abs(Math.hypot(Number(part), Number(unseen)) - un) <= 0.01 * un + 0.002, line);
		await tid(a, `mtwr-hold-${ch}-widen`).check();
		const g = a.locator(`[data-testid="mtwr-hold-${ch}-gate"]`);
		widened[ch] = Math.min(Math.ceil(un) + 10, 100);
		await g.fill(String(widened[ch]));
		await g.blur();
	}
	await until(a, 'Resolve offered', async (p) => (await attr(p, 'mtwr-hold-resolve', 'aria-disabled')) === 'false', 20_000);
	await tid(a, 'mtwr-hold-resolve').click();
	await until(a, 'the review', async (p) => (await runState(p)) === 'review', 60_000);
	const said = await Promise.all(held.map(async (ch) => [ch, await text(a, `mtwr-pred-answer-${ch}`).catch(() => '')]));
	check('the prediction states each widened gate', said.every(([ch, w]) => w.includes(`Gate widened to ${widened[ch]} %`)), said.map(([ch, w]) => `${ch}: ${w}`).join('; '));
	await shot(a, 'tall_widened');
	await tid(a, 'review-proceed').click();
	await until(a, 'the tall run finished', async (p) => (await runState(p)) === 'finished', 600_000);
	const tallEnd = await attr(a, 'run-end', 'data-outcome');
	check('the tall run completes under its widened gates', tallEnd === 'completed', `${tallEnd}: ${await text(a, 'run-end')}`);
	await shot(a, 'tall_finished');
} catch (err) {
	// The abort key's check stops the script by throwing nothing.
	failed = err;
	if (err !== null) console.error(err);
	if (err !== null && page) await shot(page, 'stopped').catch(() => {});
} finally {
	await browser.close();
	stopAll();
	fs.rmSync(REF_DIR, { recursive: true, force: true });
	fs.rmSync(TALL_DIR, { recursive: true, force: true });
}
const passed = results.filter((r) => r.ok).length;
console.log(`\n${passed} of ${results.length} checks passed${failed ? `; stopped: ${failed.message}` : ''}.`);
process.exit(failed ? 1 : 0);
