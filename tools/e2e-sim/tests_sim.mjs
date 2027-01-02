// The project's tests over the real services: a project made on the landing page, then Random, Sine and
// Classical Shock applied and run on the simulator, driven through the installed Chrome as an operator
// drives them, with every check made on the screen, on the run folders and on the saved project.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/tests_sim.mjs [--exe <sds-control>] [--python <python with hertzforge installed>]
//                                    [--shots <dir>] [--headed]
//
// Without `--exe` it builds `sds-control` (release) and runs that. It starts the control service and
// the analysis service (loopback, free ports, one new temporary data folder) and the shell's dev
// server, and stops all three. Not part of `npm --prefix ui test`.
//
// 1. New Project: its file is made at once, and it names the operator.
// 2. Each test: Apply Setup saves the setup and its channel table in a test of the project; the run
//    (Sine is aborted, the others go to their end) adds itself to that test with how it ended and SIM
//    in words, and the operator is still on its run screen. The project is Unsaved, and its file is
//    not written to.
// 3. A reload: the same tree. Save, and the saved file has all of it when it is opened again.
// 4. Open in Analysis shows the run the project has, and adds nothing.
// 5. The analysis service is stopped, a run is made and the page reloaded: the run waits, and is in
//    its project once the service is back and the project is open.
// 6. A run belongs to the project of the window that started it: another project opened as it runs,
//    the analysis service started again as it runs, control passed to a second window and to a
//    script, and the window closed as it runs. No other project gets it, and where its own is not
//    open a window says that it waits.
// 7. A setup applied while the analysis service is stopped waits for its project in the same way,
//    through a reload and a new service.
// 8. Which project it is goes by the project and not by its path: its file moved and a new project of
//    the name made there, another project saved over it (which asks first, and again where the file
//    changed meanwhile), and a copy of it, which waits for a person to say so. A project saved under
//    another name is another one: a run started and a setup applied in it do not go to the first. Its
//    file under a new name may be a copy, so a person puts the run in its test there; left without a
//    save, the run waits for it again. A second window that has the project open adds the run where the
//    first has another, whose run card says so, and one that has a copy open does not. A run whose
//    control service is killed is added as it is, and no other project is offered it.
// 9. A .mat saved from a project is an export: the project stays Unsaved, and a setup applied in it is
//    named before another project takes its place, and waits. Where another program put a newer drive
//    limit in the test meanwhile, the setup does not go over that by itself, and a person can put it there.

import { chromium } from 'playwright-core';
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { freePort, openPane, screenshots, showRow, waitFor } from './harness.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(name);
	return i >= 0 ? args[i + 1] : undefined;
};
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-tests-sim'));
fs.mkdirSync(SHOTS, { recursive: true });
const { shot, shots } = screenshots(SHOTS, 'tests_sim');
const SCRATCH = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-tests-sim-'));
const DATA_ROOT = path.join(SCRATCH, 'data');
const PROJECTS = path.join(SCRATCH, 'projects');
for (const dir of [DATA_ROOT, PROJECTS]) fs.mkdirSync(dir);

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

// ---- checks -----------------------------------------------------------------------------------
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
const field = (page, id) => page.locator(`input[data-testid="${id}"], select[data-testid="${id}"], textarea[data-testid="${id}"], [data-testid="${id}"] input`).first();
async function fill(locator, value) {
	await locator.fill(String(value));
	await locator.blur();
}
const fillId = (page, id, value) => fill(field(page, id), value);
const section = (page, id) => tid(page, `tab-${id}`).click();
const ready = (page, id) => until(page, 'the setup checked clean', async (p) => (await attr(p, id, 'data-ready')) === 'true', 45_000);
const outcomeOf = (page) => attr(page, 'run-state', 'data-outcome');
const hash = (page) => new URL(page.url()).hash;

/** The runs of the tree as it says them: each test's name, then its runs. */
const runsSaid = (page) => page.locator('.row.test, .row.run').evaluateAll((rows) => rows.map((r) => r.innerText.replace(/\s+/g, ' ').trim().replace(/ (\d\d-\d\d )?\d{1,2}:\d\d$/, '')));
const objects = async (page) => Number(/(\d+) object/.exec(await text(page, 'project-panel'))?.[1] ?? 0);

// ---- the tests --------------------------------------------------------------------------------
// Each: its screen, the name its test is given, its shortest setup, and how its run is ended.
const TESTS = [
	{
		screen: 'random', name: 'Random', arm: true, ends: 'Complete',
		async setup(a) {
			await section(a, 'station');
			await fill(a.locator('#ch-0-sens'), 1000);
			await fill(a.locator('#ch-0-range'), 5);
			await showRow(a, 'channel-role-1');
			await fill(a.locator('#ch-1-range'), 1);
			await until(a, 'the table check', async (p) => tid(p, 'table-apply').isEnabled());
			await tid(a, 'table-apply').click();
			await until(a, 'the table applied', async (p) => /applied \(revision \d+\)/.test(await text(p, 'note')));
			await section(a, 'test');
			for (let n = await a.locator('[data-testid^="bp-row-"]').count(); n > 2; n--) await a.getByRole('button', { name: `Remove row ${n}`, exact: true }).click();
			await fill(a.locator('#bp-0-f'), 20);
			await fill(a.locator('#bp-0-v'), '2e-5');
			if (await tid(a, 'bp-1-psd').count()) await tid(a, 'bp-1-psd').click();
			await fill(a.locator('#bp-1-f'), 2000);
			await fill(a.locator('#bp-1-v'), '2e-5');
			await a.locator('#acq-fs').selectOption('12800');
			await a.locator('#acq-npts').selectOption('2048');
			await fill(a.locator('#acq-navg'), 4);
			await section(a, 'schedule');
			await tid(a, 'schedule-auto').click();
			for (const i of [0, 1, 2, 3]) await fill(a.locator(`#lv-${i}-dw`), 2);
			await fill(a.locator('#lv-full'), 4);
			await section(a, 'control');
			if (await tid(a, 'ctl-review').isChecked()) await tid(a, 'ctl-review').uncheck({ force: true });
			await fill(a.locator('#ctl-pre-max'), 0.2);
			await section(a, 'limits');
			await fill(a.locator('#ctl-drive_ceiling_vrms'), 0.3);
		}
	},
	{
		screen: 'sine', name: 'Sine', aborts: true, ends: 'Aborted',
		async setup(a) {
			await section(a, 'limits');
			await fillId(a, 'sine-drive-ceiling', 2);
			await fillId(a, 'sine-drive-abort', 3);
			await section(a, 'profile');
			await tid(a, 'sine-profile-paste').fill('freq_hz, accel_g\n20, 0.5\n2000, 0.5\n');
			await tid(a, 'sine-profile-read-text').click();
			await until(a, 'the pasted rows', async (p) => /Read 2 rows/.test(await text(p, 'sine-profile-imported')), 20_000);
			await ready(a, 'sine-ready');
		}
	},
	{
		screen: 'shock', name: 'Classical Shock', ends: 'Complete',
		async setup(a) {
			await section(a, 'pulse');
			await fillId(a, 'shock-amplitude', 1);
			await section(a, 'identification');
			await tid(a, 'shock-id-nfft').selectOption('8192');
			await section(a, 'limits');
			// 1 g takes the simulator 2.107 V
			await fillId(a, 'shock-drive-ceiling', 2.5);
			await fillId(a, 'shock-drive-abort', 3);
			await section(a, 'pulse');
			await ready(a, 'shock-ready');
		}
	}
];

const verb = async (a, id) => {
	const b = tid(a, id);
	await until(a, `${id} offered`, async () => (await b.isVisible()) && (await b.isEnabled()) && (await b.getAttribute('aria-disabled')) !== 'true', 30_000);
	await b.click();
};
/** The run started, and carried to its end or aborted once it drives. */
async function run(a, t) {
	if (t.arm) {
		await verb(a, 'act-arm');
		await until(a, 'armed', async (p) => (await attr(p, 'run-state', 'data-state')) === 'armed');
	}
	await verb(a, 'act-start');
	const proceed = tid(a, 'review-proceed');
	await until(a, `the ${t.name} run to end`, async () => {
		if (await outcomeOf(a)) return true;
		if ((await proceed.count()) && (await proceed.isVisible()) && (await proceed.getAttribute('aria-disabled')) !== 'true') await proceed.click().catch(() => {});
		else if (t.aborts && (await attr(a, 'run-state', 'data-state')) === 'running') await tid(a, 'act-abort').click().catch(() => {});
		return false;
	}, 240_000);
}

// ---- the services -----------------------------------------------------------------------------
let exe = flag('--exe');
if (!exe) {
	console.log('building the control service (release)');
	execFileSync('cargo', ['build', '--release', '-q', '-p', 'sds-control', '--locked'], { cwd: ROOT, stdio: 'inherit' });
	const TARGET = process.env.CARGO_TARGET_DIR ? path.resolve(process.env.CARGO_TARGET_DIR) : path.join(ROOT, 'target');
	exe = path.join(TARGET, 'release', process.platform === 'win32' ? 'sds-control.exe' : 'sds-control');
}
const env = { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT };
const [controlPort, analysisPort, shellPort] = [await freePort(), await freePort(), await freePort()];
async function controlService() {
	const { child, log } = start('sds-control', exe, ['--port', String(controlPort)], { env });
	await waitFor('the control service', () => log.join('').includes('listening on ws://127.0.0.1:'), 30_000);
	return child;
}
const control = await controlService();
async function analysis() {
	const { child } = start('analysis', PYTHON, ['-m', 'hertzforge', 'serve', '--port', String(analysisPort)], { env });
	await waitFor('the analysis service', () => new Promise((resolve) => {
		const s = net.connect(analysisPort, '127.0.0.1', () => (s.end(), resolve(true)));
		s.on('error', () => resolve(false));
	}), 60_000);
	return child;
}
let served = await analysis();
start('shell', process.execPath, [path.join(ROOT, 'ui', 'node_modules', 'vite', 'bin', 'vite.js'), 'dev', '--host', '127.0.0.1', '--port', String(shellPort), '--strictPort'], { cwd: path.join(ROOT, 'ui') });
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok);
const URL_ = `http://127.0.0.1:${shellPort}/?control=ws://127.0.0.1:${controlPort}/&analysis=ws://127.0.0.1:${analysisPort}/&theme=light`;
console.log(`control ${controlPort}, analysis ${analysisPort}, data ${DATA_ROOT}, shell ${URL_}`);

const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !args.includes('--headed') });
let failed = null;
let a = null;
const wrong = [];
/** The page is up, both services with it. */
const connected = async (analysisToo = true, page = a) => {
	await until(page, 'the control service on the page', async (p) => (await attr(p, 'conn-control', 'data-status')) === 'open');
	if (analysisToo) await until(page, 'the analysis service on the page', async (p) => (await attr(p, 'conn-analysis', 'data-status')) === 'open');
};
const takeControl = async (page = a) => {
	await until(page, 'the session', async (p) => ['observer', 'controller'].includes(await attr(p, 'session-role', 'data-role')));
	if ((await attr(page, 'session-role', 'data-role')) !== 'controller') await tid(page, 'claim').click();
	await until(page, 'control', async (p) => (await attr(p, 'session-role', 'data-role')) === 'controller');
};
const reload = async () => {
	await a.waitForTimeout(500);
	await a.reload();
};
try {
	a = await (await browser.newContext({ viewport: { width: 1440, height: 1000 } })).newPage();
	a.on('pageerror', (e) => wrong.push(String(e)));
	a.on('dialog', (d) => void d.accept());

	// ---- 1. the project ---------------------------------------------------------------------------
	await a.goto(URL_);
	await tid(a, 'landing').waitFor({ timeout: 60_000 });
	await connected();
	await tid(a, 'landing-new').click();
	await fillId(a, 'project-form-name', 'Bracket Qual');
	await fillId(a, 'project-form-folder', PROJECTS);
	await fillId(a, 'project-form-operator', 'Bench operator');
	await tid(a, 'project-form-submit').click();
	const file = path.join(PROJECTS, 'Bracket Qual.hforge');
	await until(a, 'the project', async (p) => /^Bracket Qual/.test(await text(p, 'project-select')));
	check('New Project makes its file at once', fs.existsSync(file), file);
	const made = fs.statSync(file).mtimeMs;

	// ---- 2. the tests -----------------------------------------------------------------------------
	for (const t of TESTS) {
		await tid(a, 'rail-acquire').click();
		await until(a, 'the package', async (p) => (await tid(p, 'test-type-chooser').isVisible()) || (await tid(p, 'test-type-back').isVisible()));
		if (!(await tid(a, 'test-type-chooser').isVisible())) await tid(a, 'test-type-back').click();
		await tid(a, `test-type-${t.screen}`).click();
		await takeControl();
		await t.setup(a);
		await verb(a, 'act-apply');
		await until(a, `the ${t.name} setup saved in the project`, async (p) => (await text(p, 'setup-in-project')) === `${t.name}, saved in Bracket Qual`, 30_000);
		await openPane(a, 'project');
		const folder = a.locator('.row.test').filter({ hasText: t.name });
		check(`${t.name}: Apply Setup makes the test, with its setup and table`, (await folder.count()) === 1 && (await tid(a, 'project-tree').innerText()).includes('Setup'), await text(a, 'setup-in-project'));
		await tid(a, 'proceed-to-run').click();
		await run(a, t);
		await until(a, 'what became of the run', async (p) => /Added to|Not Added/.test(await text(p, 'run-in-project')), 60_000);
		const said = await text(a, 'run-in-project');
		check(`${t.name}: the run adds itself to its test`, said.startsWith(`Added to ${t.name} as Run 1, in Bracket Qual.`), said);
		check(`${t.name}: the operator is still on the run screen`, hash(a).startsWith(`#acquire/${t.screen}`) && (await tid(a, 'run-in-project').isVisible()), hash(a));
		await openPane(a, 'project');
		const rows = await runsSaid(a);
		check(`${t.name}: the tree says how it ended, and that it was simulated`, rows[rows.findIndex((r) => r.startsWith(t.name)) + 1] === `Run 1 ${t.ends} SIM`, rows.join(' | '));
		await shot(a, `ended_${t.screen}`);
	}
	check('the project is not saved by any of it', /Unsaved/.test(await text(a, 'project-select')) && fs.statSync(file).mtimeMs === made);

	// ---- 3. reload, save, reload --------------------------------------------------------------------
	const tree = await runsSaid(a);
	const count = await objects(a);
	await reload();
	await connected();
	await until(a, 'the project after the reload', async (p) => (await objects(p)) === count, 60_000);
	await openPane(a, 'project');
	check('after a reload the tree is the same, and no run was added again', JSON.stringify(await runsSaid(a)) === JSON.stringify(tree), (await runsSaid(a)).join(' | '));
	await a.keyboard.press('ControlOrMeta+s');
	await until(a, 'the save', async (p) => !/Unsaved/.test(await text(p, 'project-select')), 60_000);
	check('Save writes the file', fs.statSync(file).mtimeMs > made);

	// ---- 4. open in analysis --------------------------------------------------------------------
	// a page that is loaded again with no run live opens at the chooser
	await tid(a, 'test-type-shock').click();
	if (!(await tid(a, 'act-open-analysis').isVisible())) await tid(a, 'flow-run').click();
	await until(a, 'the run screen', async (p) => tid(p, 'act-open-analysis').isVisible(), 30_000);
	await tid(a, 'act-open-analysis').click();
	await until(a, 'Analysis', async (p) => !hash(p).startsWith('#acquire'), 60_000);
	const picked = await a.locator('[data-testid^="object-"][aria-selected="true"]').count();
	check('Open in Analysis picks the run the project has, and adds nothing', picked > 1 && (await objects(a)) === count, `${picked} picked, ${await objects(a)} objects`);
	await shot(a, 'analysis');

	// ---- 5. a run with the analysis service stopped -----------------------------------------------
	await tid(a, 'rail-acquire').click();
	await takeControl();
	await verb(a, 'act-reset');
	const stopped = new Promise((resolve) => served.once('exit', resolve));
	served.kill();
	await stopped;
	await until(a, 'the service gone from the page', async (p) => (await attr(p, 'conn-analysis', 'data-status')) !== 'open', 30_000);
	const last = TESTS.at(-1);
	await run(a, last);
	await until(a, 'why the run waits', async (p) => /Not Added/.test(await text(p, 'run-in-project')), 30_000);
	check('with the analysis service stopped the run says why it is not added, and is safe', /The analysis service is not answering\. The run is safe in its folder/.test(await text(a, 'run-in-project')), await text(a, 'run-in-project'));
	await shot(a, 'waits');
	await reload();
	await connected(false);
	served = await analysis();
	await connected();
	const recent = a.locator('[data-testid="landing-recent-open"], [data-testid="project-select"]').first();
	await recent.waitFor({ timeout: 60_000 });
	await until(a, 'the project open again', async (p) => {
		if ((await p.locator('[data-testid="project-select"]').count()) && /^Bracket Qual/.test(await text(p, 'project-select'))) return true;
		if (await p.locator('[data-testid="landing-recent-open"]').count()) await p.locator('[data-testid="landing-recent-open"]').first().click().catch(() => {});
		else {
			await p.goto(URL_);
			await p.waitForTimeout(2000);
		}
		return false;
	}, 60_000);
	await until(a, 'the run that waited', async (p) => (await runsSaid(p)).at(-1) === 'Run 2 Complete SIM', 60_000);
	check('once the service is back and the project is open, the run is added to its test', true, (await runsSaid(a)).join(' | '));
	check('and once only', (await runsSaid(a)).length === tree.length + 1);

	// ---- 6. whose run it is -----------------------------------------------------------------------
	const context = a.context();
	const open = async (page, name) => {
		await tid(page, 'project-open').click();
		await page.locator('[data-testid="project-recent"] button.pick', { hasText: name }).first().click();
		await until(page, `${name} open`, async (p) => (await text(p, 'project-select')).startsWith(name));
	};
	const save = async (page) => {
		await page.keyboard.press('ControlOrMeta+s');
		await until(page, 'the save', async (p) => !/Unsaved/.test(await text(p, 'project-select')), 60_000);
	};
	const sineRuns = async (page) => {
		await openPane(page, 'project');
		const rows = await runsSaid(page);
		const from = rows.findIndex((r) => r.startsWith('Sine'));
		return from < 0 ? [] : rows.slice(from + 1, from + 1 + Number(/(\d+) runs?/.exec(rows[from])?.[1] ?? 0));
	};
	const onSine = async (page) => {
		// opening a project may have left the test screen
		if (!hash(page).startsWith('#acquire/sine')) {
			await tid(page, 'rail-acquire').click();
			await page.waitForTimeout(500);
			if (await tid(page, 'test-type-sine').isVisible()) await tid(page, 'test-type-sine').click();
		}
	};
	const sineRun = async (page) => {
		await onSine(page);
		await until(page, 'the sine screen', async (p) => (await tid(p, 'act-start').isVisible()) || (await tid(p, 'act-reset').isVisible()) || (await tid(p, 'flow-run').isVisible()), 30_000);
		if (!(await tid(page, 'act-start').isVisible()) && !(await tid(page, 'act-reset').isVisible())) await tid(page, 'flow-run').click();
		if (await tid(page, 'act-reset').isVisible()) await verb(page, 'act-reset');
		await verb(page, 'act-start');
		await until(page, 'the sweep', async (p) => {
			const proceed = tid(p, 'review-proceed');
			if ((await proceed.count()) && (await proceed.isVisible()) && (await proceed.getAttribute('aria-disabled')) !== 'true') await proceed.click().catch(() => {});
			return (await attr(p, 'run-state', 'data-state')) === 'running';
		}, 120_000);
	};
	const abort = async (page) => {
		await verb(page, 'act-abort');
		await until(page, 'the end of the run', async (p) => (await outcomeOf(p)) !== null && (await outcomeOf(p)) !== '', 60_000);
	};
	const testsSaid = async (page) => (await openPane(page, 'project'), page.locator('.row.test').allInnerTexts());
	const heldSaid = async (page) => ((await tid(page, 'run-held').count()) ? text(page, 'run-held') : '');
	const waitsSaid = /^1 run made in Bracket Qual( \([^)]+\))? waits for it\./;
	const added = (page, n) => until(page, `sine run ${n} in its project`, async (p) => (await sineRuns(p)).length === n, 60_000);

	// a second window, with a project of its own
	const b = await context.newPage();
	b.on('pageerror', (e) => wrong.push(String(e)));
	await b.goto(URL_);
	await tid(b, 'landing').waitFor({ timeout: 60_000 });
	await connected(true, b);
	await tid(b, 'landing-new').click();
	await fillId(b, 'project-form-name', 'Deck Survey');
	await fillId(b, 'project-form-folder', PROJECTS);
	await tid(b, 'project-form-submit').click();
	await until(b, 'the second project', async (p) => /^Deck Survey/.test(await text(p, 'project-select')));

	await a.bringToFront();
	await tid(a, 'rail-acquire').click();
	await until(a, 'the package', async (p) => (await tid(p, 'test-type-chooser').isVisible()) || (await tid(p, 'test-type-back').isVisible()));
	if (!(await tid(a, 'test-type-chooser').isVisible())) await tid(a, 'test-type-back').click();
	await tid(a, 'test-type-sine').click();
	await takeControl();
	// the control service holds its setup still
	await verb(a, 'proceed-to-run');
	check('no setup is said to be changed since a run that ran it', (await a.locator('[data-testid="setup-changed"]').count()) === 0);
	await save(a);

	await sineRun(a);
	await open(a, 'Deck Survey');
	await openPane(a, 'project');
	check('with another project opened as it runs, the window says where the run goes', /^The run that is live was started in Bracket Qual\./.test(await heldSaid(a)), await heldSaid(a));
	await abort(a);
	await until(a, 'that the run waits', async (p) => waitsSaid.test(await heldSaid(p)), 60_000);
	check('that project does not get it, and says that it waits', (await runsSaid(a)).length === 0, await heldSaid(a));
	await shot(a, 'waits_for_its_project');
	await tid(a, 'run-held-open').click();
	await added(a, 2);
	check('opened again, its own project has it, on the screen of the run', hash(a).startsWith('#acquire/sine') && (await sineRuns(a)).at(-1) === 'Run 2 Aborted SIM' && (await heldSaid(a)) === '', (await sineRuns(a)).join(' | '));
	await save(a);

	await sineRun(a);
	const ended = new Promise((resolve) => served.once('exit', resolve));
	served.kill();
	await ended;
	served = await analysis();
	await connected();
	await tid(a, 'notice-lost').waitFor({ timeout: 60_000 });
	await abort(a);
	await until(a, 'that the run waits', async (p) => (await openPane(p, 'project'), waitsSaid.test(await heldSaid(p))), 60_000);
	check('the analysis service started again as it runs: the empty project does not get the run', (await runsSaid(a)).length === 0, await heldSaid(a));
	await tid(a, 'notice-lost').getByRole('button', { name: 'Open It Again' }).click();
	await added(a, 3);
	check('opened again, the project has the run', (await sineRuns(a)).at(-1) === 'Run 3 Aborted SIM', (await sineRuns(a)).join(' | '));
	await save(a);

	// a setup applied while the analysis service is away waits for its project, through a reload and a new service
	const gone = new Promise((resolve) => served.once('exit', resolve));
	served.kill();
	await gone;
	await onSine(a);
	await until(a, 'the sine screen', async (p) => tid(p, 'flow-setup').isVisible(), 30_000);
	if (await tid(a, 'act-reset').isVisible()) await verb(a, 'act-reset');
	await tid(a, 'flow-setup').click();
	await section(a, 'limits');
	await fillId(a, 'sine-drive-abort', 4);
	await ready(a, 'sine-ready');
	await verb(a, 'act-apply');
	await until(a, 'that the setup waits', async (p) => /It is saved in Bracket Qual once the service is back\./.test(await text(p, 'setup-not-kept')), 30_000);
	await a.reload();
	served = await analysis();
	// the address names a workspace, so the page opens there and not on the landing page
	await connected();
	await until(a, 'that the setup waits after the reload', async (p) => (await openPane(p, 'project'), /^1 setup applied in Bracket Qual waits for it\. Sine setup/.test(await heldSaid(p))), 60_000);
	check('a setup applied while the service was away waits after a reload, and the empty project does not get it', (await objects(a)) === 0, await heldSaid(a));
	await shot(a, 'setup_waits');
	await tid(a, 'run-held-open').click();
	await until(a, 'the setup in its project', async (p) => (await text(p, 'project-select')).startsWith('Bracket Qual') && (await openPane(p, 'project'), (await heldSaid(p)) === '') && (await tid(p, 'setup-changed').count()) === 1, 60_000);
	check('opened again, the project has it, and is not saved by itself', /Unsaved/.test(await text(a, 'project-select')) && (await sineRuns(a)).length === 3, await text(a, 'setup-changed'));
	await save(a);
	await connected();
	await onSine(a);
	await takeControl();
	// the second window lost its project with the service too
	await connected(true, b);
	await open(b, 'Deck Survey');

	await sineRun(a);
	await tid(a, 'release').click();
	await b.bringToFront();
	await tid(b, 'rail-acquire').click();
	await takeControl(b);
	await abort(b);
	await added(a, 4);
	await openPane(b, 'project');
	check('control passed to a second window, which ends it: the project of the first gets it, and the second none', (await sineRuns(a)).at(-1) === 'Run 4 Aborted SIM' && (await runsSaid(b)).length === 0, (await sineRuns(a)).join(' | '));
	await tid(b, 'release').click();
	await a.bringToFront();
	await takeControl();
	await save(a);

	await sineRun(a);
	await tid(a, 'release').click();
	const script = await a.evaluate((url) => new Promise((resolve, reject) => {
		const socket = new WebSocket(url);
		const calls = [['session.claim', { name: 'script' }], ['sine.abort', {}], ['session.release', {}]];
		const next = (id) => (id < calls.length ? socket.send(JSON.stringify({ type: 'request', id, method: calls[id][0], params: calls[id][1] })) : (socket.close(), resolve('done')));
		socket.onopen = () => next(0);
		socket.onerror = () => reject(new Error('the script was not answered'));
		socket.onmessage = (e) => {
			const said = typeof e.data === 'string' ? JSON.parse(e.data) : {};
			if (said.type === 'response') said.ok === false || said.error ? reject(new Error(e.data)) : next(said.id + 1);
		};
	}), `ws://127.0.0.1:${controlPort}/`);
	await added(a, 5);
	check('a script takes control and ends it: the window that started it adds it', script === 'done' && (await sineRuns(a)).at(-1) === 'Run 5 Aborted SIM', (await sineRuns(a)).join(' | '));
	await takeControl();
	await save(a);

	await sineRun(a);
	await a.close();
	a = b;
	await a.bringToFront();
	await openPane(a, 'project');
	await until(a, 'word of the live run', async (p) => /^The run that is live was started in Bracket Qual\./.test(await heldSaid(p)), 30_000);
	check('the window closed as it runs: another says whose run is live, before it has control', (await attr(a, 'session-role', 'data-role')) !== 'controller', await heldSaid(a));
	await tid(a, 'rail-acquire').click();
	await until(a, 'the seat to be free', async (p) => (await tid(p, 'claim').isVisible()) && (await tid(p, 'claim').isEnabled()), 90_000);
	await takeControl();
	await abort(a);
	await until(a, 'that the run waits', async (p) => waitsSaid.test(await heldSaid(p)), 60_000);
	await a.waitForTimeout(8_000);
	check('and its project, another one, does not get it', (await runsSaid(a)).length === 0 && waitsSaid.test(await heldSaid(a)), await heldSaid(a));
	await tid(a, 'run-held-open').click();
	await added(a, 6);
	check('its own project gets it from whichever window opens it next', (await sineRuns(a)).at(-1) === 'Run 6 Aborted SIM' && (await heldSaid(a)) === '', (await sineRuns(a)).join(' | '));

	// ---- 8. which project it is, and which window adds it -------------------------------------------
	a.on('dialog', (d) => void d.accept());
	const deck = path.join(PROJECTS, 'Deck Survey.hforge');
	const moved = path.join(PROJECTS, 'Moved.hforge');
	const copy = path.join(PROJECTS, 'Copy.hforge');
	const other = /holds another project now\./;
	const typed = async (page, at) => {
		await tid(page, 'project-path').fill(at);
		await tid(page, 'project-path').press('Enter');
	};
	const openAt = async (page, at) => {
		await tid(page, 'project-open').click();
		await typed(page, at);
		await until(page, `${path.basename(at)} open`, async (p) => (await tid(p, 'project-path').count()) === 0 && (await text(p, 'project-select')).includes(path.basename(at)), 60_000);
	};
	/** A run of the project open now, aborted with the other one open. */
	const runAway = async (page) => {
		await save(page);
		await sineRun(page);
		await openAt(page, deck);
		await abort(page);
		await until(page, 'that the run waits', async (p) => waitsSaid.test(await heldSaid(p)), 60_000);
	};
	await runAway(a);
	fs.renameSync(file, moved);
	await tid(a, 'project-new').click();
	await fillId(a, 'project-form-name', 'Bracket Qual');
	await fillId(a, 'project-form-folder', PROJECTS);
	await tid(a, 'project-form-submit').click();
	await until(a, 'the new project', async (p) => (await text(p, 'project-select')).startsWith('Bracket Qual') && fs.existsSync(file));
	await a.waitForTimeout(8_000);
	check('a new project made where its file was does not get the run, and says so', (await runsSaid(a)).length === 0 && other.test(await heldSaid(a)), await heldSaid(a));
	await shot(a, 'another_project_there');
	await openAt(a, moved);
	await a.waitForTimeout(8_000);
	check('with another project at its path, a file with its id gets it by a person only', (await sineRuns(a)).length === 6 && (await tid(a, 'run-held-add').isVisible()), await heldSaid(a));
	await tid(a, 'run-held-add').click();
	await added(a, 7);
	check('its own project has it under the name it was given on the disk', (await heldSaid(a)) === '', (await sineRuns(a)).join(' | '));

	await runAway(a);
	fs.copyFileSync(moved, copy);
	const before = fs.statSync(moved).mtimeMs;
	await a.keyboard.press('ControlOrMeta+Shift+s');
	await typed(a, moved);
	await tid(a, 'notice-changed-file').waitFor({ timeout: 30_000 });
	check('Save As over another file asks first, and nothing is written', /already has a file named Moved\.hforge/.test(await text(a, 'notice-changed-file')) && fs.statSync(moved).mtimeMs === before, await text(a, 'notice-changed-file'));
	check('and it says that a run waits for the project in it', /1 run waits for the project in that file\./.test(await text(a, 'notice-changed-file')));
	fs.copyFileSync(file, moved);
	const changed = fs.statSync(moved).mtimeMs;
	await tid(a, 'notice-changed-file').getByRole('button', { name: 'Save Over It' }).click();
	await until(a, 'that it is asked again', async (p) => (await tid(p, 'notice-changed-file').count()) === 1 && /was changed after the question about it/.test(await text(p, 'notice-changed-file')), 30_000);
	check('a file that changed as the question stood is asked about again, and not written over', fs.statSync(moved).mtimeMs === changed, await text(a, 'notice-changed-file'));
	await tid(a, 'notice-changed-file').getByRole('button', { name: 'Save Over It' }).click();
	await until(a, 'the save over it', () => fs.statSync(moved).mtimeMs !== changed, 30_000);
	await a.waitForTimeout(8_000);
	check('another project saved over its file does not get the run', (await runsSaid(a)).length === 0 && /was saved over with another project|holds another project now\./.test(await heldSaid(a)) && (await tid(a, 'run-held-open').count()) === 0, await heldSaid(a));
	await openAt(a, copy);
	await a.waitForTimeout(8_000);
	check('a copy of its file does not get it by itself, and offers to add it', (await sineRuns(a)).length === 7 && (await tid(a, 'run-held-add').isVisible()), await heldSaid(a));
	await tid(a, 'run-held-add').click();
	await added(a, 8);
	check('and gets it by a person', (await heldSaid(a)) === '', (await sineRuns(a)).join(' | '));

	// the last job as the template of the next: a project of its own from then on
	const job2 = path.join(PROJECTS, 'Job2.hforge');
	const job2Named = path.join(PROJECTS, 'Job2 Final.hforge');
	const inJob2 = /made in Bracket Qual \(Job2\.hforge\) waits for it\./;
	await save(a);
	await a.keyboard.press('ControlOrMeta+Shift+s');
	await typed(a, job2);
	await until(a, 'the next job', async (p) => (await text(p, 'project-select')).includes('Job2.hforge') && fs.existsSync(job2), 30_000);
	await sineRun(a);
	await openAt(a, copy);
	await abort(a);
	await until(a, 'that the run waits for the next job', async (p) => inJob2.test(await heldSaid(p)), 60_000);
	await a.waitForTimeout(8_000);
	check('a run started after a Save As does not go to the project of the first file, and is said by its file', (await sineRuns(a)).length === 8 && inJob2.test(await heldSaid(a)), await heldSaid(a));
	await shot(a, 'waits_for_the_next_job');
	fs.renameSync(job2, job2Named);
	await openAt(a, job2Named);
	await a.waitForTimeout(8_000);
	check('its file under another name does not get it by itself: it may be a copy, and is said to be', (await sineRuns(a)).length === 8 && /This file may be .* under another name, or a copy of it\./.test(await heldSaid(a)), await heldSaid(a));
	const its = await text(a, 'run-held-add');
	const tests = (await testsSaid(a)).length;
	await tid(a, 'run-held-add').click();
	await added(a, 9);
	check('a person puts it in its own test there, and not in a new one', /^Add to (?!This Project)/.test(its) && (await testsSaid(a)).length === tests && (await heldSaid(a)) === '', `${its}: ${(await sineRuns(a)).join(' | ')}`);

	// left without a save, what was added waits for its project again
	await tid(a, 'project-open').click();
	await typed(a, deck);
	const question = a.locator('[role=dialog], [role=alertdialog]').last();
	await question.waitFor({ timeout: 30_000 });
	const asks = (await question.innerText()).replace(/\s+/g, ' ');
	check('the question before another project takes its place names the run that was added', /1 run added and not saved/.test(asks), asks);
	await question.getByRole('button', { name: 'Open', exact: true }).click();
	await until(a, 'the other project', async (p) => (await text(p, 'project-select')).includes(path.basename(deck)), 60_000);
	await until(a, 'that the run waits again', async (p) => waitsSaid.test(await heldSaid(p)), 60_000);
	check('and it waits for that project again', (await runsSaid(a)).length === 0, await heldSaid(a));
	await openAt(a, job2Named);
	await added(a, 9);
	check('where it goes back in', (await heldSaid(a)) === '', (await sineRuns(a)).join(' | '));
	await save(a);

	const away = new Promise((resolve) => served.once('exit', resolve));
	served.kill();
	await away;
	await onSine(a);
	await until(a, 'the sine screen', async (p) => tid(p, 'flow-setup').isVisible(), 30_000);
	if (await tid(a, 'act-reset').isVisible()) await verb(a, 'act-reset');
	await tid(a, 'flow-setup').click();
	await section(a, 'limits');
	await fillId(a, 'sine-drive-abort', 3.5);
	await ready(a, 'sine-ready');
	await verb(a, 'act-apply');
	await until(a, 'that the setup waits', async (p) => /once the service is back\./.test(await text(p, 'setup-not-kept')), 30_000);
	served = await analysis();
	await connected();
	await openAt(a, copy);
	await a.waitForTimeout(8_000);
	const setupWaits = /^1 setup applied in Bracket Qual \(Job2 Final\.hforge\) waits for it\./;
	check('a setup applied after a Save As does not go to the project of the first file', setupWaits.test(await heldSaid(a)) && !/Unsaved/.test(await text(a, 'project-select')), await heldSaid(a));
	await openAt(a, job2Named);
	await until(a, 'the setup in its project', async (p) => (await openPane(p, 'project'), (await heldSaid(p)) === '') && /Unsaved/.test(await text(p, 'project-select')), 60_000);
	check('and goes to its own', true);
	await save(a);
	await openAt(a, copy);
	await a.waitForTimeout(1_000);
	await onSine(a);
	await takeControl();

	await save(a);
	await sineRun(a);
	await openAt(a, deck);
	const second = await context.newPage();
	second.on('pageerror', (e) => wrong.push(String(e)));
	// an address that names a workspace opens there, and not on the landing page
	await second.goto(`${URL_}#acquire`);
	await connected(true, second);
	const copy2 = path.join(PROJECTS, 'Copy2.hforge');
	fs.copyFileSync(copy, copy2);
	await openAt(second, copy2);
	await abort(a);
	await second.waitForTimeout(10_000);
	check('a second window that has a copy open does not add it', (await sineRuns(second)).length === 8 && (await tid(second, 'run-held-add').isVisible()), await heldSaid(second));
	await openAt(second, copy);
	await added(second, 9);
	check('a second window that has its project open adds it where the first has another', (await sineRuns(second)).at(-1) === 'Run 9 Aborted SIM' && (await heldSaid(second)) === '' && (await runsSaid(a)).length === 0, (await sineRuns(second)).join(' | '));
	await until(a, 'nothing to wait in the first', async (p) => (await heldSaid(p)) === '', 30_000);
	const card = await text(a, 'run-in-project');
	check('and the window that ran it says where it went', /^Added to Sine as Run 9, in .*, by another window\. The project there is not saved yet\./.test(card), card);
	await save(second);
	await second.close();
	await a.bringToFront();

	await openAt(a, copy);
	await sineRun(a);
	const killed = new Promise((resolve) => control.once('exit', resolve));
	control.kill('SIGKILL');
	await killed;
	await controlService();
	await connected();
	await added(a, 10);
	check('a run whose control service was killed is in its project as it is, and waits for nothing', (await heldSaid(a)) === '', (await sineRuns(a)).join(' | '));
	await save(a);
	await openAt(a, deck);
	await a.waitForTimeout(8_000);
	check('and no other project says that it waits, or is offered it', (await heldSaid(a)) === '' && (await runsSaid(a)).length === 0);
	await openAt(a, copy);
	await a.waitForTimeout(8_000);
	check('its own has it once', (await sineRuns(a)).length === 10, (await sineRuns(a)).join(' | '));

	// ---- 9. an export, and a setup that waited while its test was changed ----------------------------
	const otherProgram = (set) => execFileSync(PYTHON, ['-c', `
import sys
from hertzforge.service import project_tests, projects
state = projects.open_file({'path': sys.argv[1]})
test = next(t for t in project_tests.listed(state.project, {})['tests'] if t['module'] == 'sine')
setup = state.project[test['setup']]
found = []
def walk(x):
    if isinstance(x, dict):
        for key in x:
            if key == 'drive_vpk_ceiling':
                found.append(x[key])
                if len(sys.argv) > 2:
                    x[key] = float(sys.argv[2])
            else:
                walk(x[key])
    elif isinstance(x, list):
        for each in x:
            walk(each)
walk(setup.config)
if len(sys.argv) > 2:
    projects.save(state, {})
print(*found)
`, copy, ...(set ? [String(set)] : [])], { encoding: 'utf8', env: { ...process.env, HERTZFORGE_DATA_ROOT: DATA_ROOT } }).trim();
	await onSine(a);
	await takeControl();
	await a.waitForTimeout(500);
	if (await tid(a, 'act-reset').isVisible()) await verb(a, 'act-reset');
	await tid(a, 'flow-setup').click();
	await section(a, 'limits');
	await fillId(a, 'sine-drive-ceiling', 1.5);
	await ready(a, 'sine-ready');
	await verb(a, 'act-apply');
	await until(a, 'the setup in the project', async (p) => /Unsaved/.test(await text(p, 'project-select')), 30_000);
	const mat = path.join(PROJECTS, 'Export.mat');
	await a.keyboard.press('ControlOrMeta+Shift+s');
	await typed(a, mat);
	const without = tid(a, 'notice-changed-file').getByRole('button', { name: 'Save Without It' });
	// some 600 MB of samples, compressed as MATLAB's format has it: about 15 MB a second
	await until(a, 'the export', async () => fs.existsSync(mat) || ((await without.count()) === 1 && (await without.click(), false)), 300_000);
	await a.waitForTimeout(3_000);
	check('a .mat saved from it is an export: the project is Unsaved still, and keeps its file', /Copy\.hforge/.test(await text(a, 'project-select')) && /Unsaved/.test(await text(a, 'project-select')), await text(a, 'project-select'));
	await tid(a, 'project-open').click();
	await typed(a, deck);
	const leaves = a.locator('[role=dialog], [role=alertdialog]').last();
	await until(a, 'the question', async () => /unsaved changes/.test(await leaves.innerText()), 30_000);
	const names = (await leaves.innerText()).replace(/\s+/g, ' ');
	check('and the setup applied in it is named before another project takes its place', /1 setup added and not saved/.test(names), names);
	await leaves.getByRole('button', { name: 'Open', exact: true }).click();
	const theirs = /^1 setup applied in Bracket Qual \(Copy\.hforge\) waits for it\./;
	await until(a, 'that the setup waits', async (p) => theirs.test(await heldSaid(p)), 60_000);
	otherProgram(1.8);
	await openAt(a, copy);
	await until(a, 'that its test was changed', async (p) => (await tid(p, 'setup-held').count()) === 1, 60_000);
	await a.waitForTimeout(8_000);
	const why = await text(a, 'setup-held');
	check('a drive limit that waited does not go over a newer one, and says so', /has changed since this one was applied/.test(why) && !/Unsaved/.test(await text(a, 'project-select')) && otherProgram() === '1.8', `${otherProgram()}: ${why}`);
	await shot(a, 'setup_changed_since');
	const puts = await text(a, 'setup-held-add');
	await tid(a, 'setup-held-add').click();
	await until(a, 'the setup in the project', async (p) => (await tid(p, 'setup-held').count()) === 0 && /Unsaved/.test(await text(p, 'project-select')), 30_000);
	await save(a);
	check('a person puts it there', puts === 'Replace the Setup of Sine' && otherProgram() === '1.5', `${puts}: ${otherProgram()}`);

	check('every run is under the data folder given', fs.readdirSync(DATA_ROOT).filter((f) => /_(random|sine|classical_shock)_/.test(f)).length === 14, fs.readdirSync(DATA_ROOT).join(', '));
	await shot(a, 'tree_at_the_end');
	check('nothing went wrong in the page', wrong.length === 0, wrong.join('; '));
} catch (e) {
	failed = e;
	console.error(e);
	if (a) await shot(a, 'failed').catch(() => {});
} finally {
	await browser.close();
	stopAll();
}
const n = results.filter((r) => r.ok).length;
console.log(`\n${n} of ${results.length} checks passed${failed ? '; stopped on a failure' : ''}. ${shots.length} screenshots in ${SHOTS}`);
if (!failed) {
	// a run that passed leaves nothing behind; one that failed leaves its data to be looked at
	await Promise.all(children.map((c) => (c.exitCode !== null || c.signalCode !== null ? null : new Promise((done) => c.once('exit', done)))));
	fs.rmSync(SCRATCH, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
}
process.exit(failed ? 1 : 0);
