// An article model's page, end to end: the golden model (`schema/golden/article_model`) imported
// into a project through the shell, opened from the project tree, read by the real analysis
// service and driven through the installed Chrome, with every check made on what the screen shows.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/article_model_page.mjs [--python <python with hertzforge installed>]
//                                             [--shots <dir>] [--prefix <word>] [--headed]
//
// It starts the analysis service (`python -m hertzforge serve`) and the shell's dev server, each on
// a free port, and stops both. There is no control service: the page is about stored data. The
// shell's own Import picks the file, through a stand-in for the desktop app's file dialog. The
// whole takes about half a minute. Not part of `npm --prefix ui test`.
//
// 1. Imported by its model.json, the model is in the project tree with its ledger. Its page says
//    what it is of, copies its hash, draws every level with a line style of its own, and tells
//    each check's verdict by word and shape.
// 2. A level is taken off the plots, and another gauge and drive are drawn.
// 3. A model with no resonance table says so, and draws no plot for it.
// 4. A project whose model was altered on disk opens, and its page is the refusal and nothing else.
// 5. A model a climb made, with a jump at a level that did not find the resonance that moved, and with
//    sixteen resonances: the page says both in one story, the legend has room for all of them, and on
//    a screen 1,100 wide the tree and the actions fold and open by the keyboard.
//
// Screenshots (1,440 by 1,000, and one of the whole page), light and dark: `<prefix>_<name>_<theme>.png`
// (prefix `article_model`).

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
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-article-model'));
const HEADED = args.includes('--headed');
const PREFIX = flag('--prefix') ?? 'article_model';
fs.mkdirSync(SHOTS, { recursive: true });
const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-article-model-data-'));
const GOLDEN = path.join(ROOT, 'schema', 'golden');
const ENV = { ...process.env, HERTZFORGE_DATA_ROOT: DATA, PYTHONPATH: path.join(ROOT, 'src') };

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
const count = (page, id) => page.locator(`[data-testid="${id}"]`).count();
const text = async (page, id) => ((await tid(page, id).textContent()) ?? '').replace(/\s+/g, ' ').trim();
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

// ---- the files --------------------------------------------------------------------------------
const model = path.join(DATA, 'bracket');
fs.cpSync(path.join(GOLDEN, 'article_model'), model, { recursive: true });
fs.copyFileSync(path.join(GOLDEN, 'model_ledger.json'), `${model}.ledger.json`);
const HASH = JSON.parse(fs.readFileSync(path.join(model, 'model.json'), 'utf-8')).content_hash;
// a model stored from a test, with no resonance table, and a project whose model was altered on disk
const bare = path.join(DATA, 'stored-from-test.hforge');
const altered = path.join(DATA, 'altered.hforge');
const climbed = path.join(DATA, 'climbed.hforge');
execFileSync(PYTHON, ['-c', `
import copy, sys, h5py
from hertzforge import Project
from hertzforge.core.article_model import ArticleModel
from hertzforge.io.article_model import content_hash
golden, bare, altered, climbed = sys.argv[1:]
import json, pathlib
def held(name):
    folder = pathlib.Path(golden) / name
    return ArticleModel(json.loads((folder / 'model.json').read_text()), (folder / 'model.bin').read_bytes())
for name, path in (('article_model_partial', bare), ('article_model', altered)):
    project = Project('Bracket')
    project.add('Example Bracket Model', held(name))
    project.save(path)
given = held('article_model')
header = {**copy.deepcopy(given.header), 'format_minor': 1}
row = header['levels'][0]['resonances'][0]
many = [{**row, 'mode': k + 1, 'f_hz': 30.0 + 9.0 * k} for k in range(16)]
header['levels'][0]['resonances'] = many
# the second level did not find the first
header['levels'][1]['resonances'] = [{**r, 'f_hz': r['f_hz'] * 0.99} for r in many[1:]]
header['climb'] = {**copy.deepcopy(held('article_model_climb').header['climb']), 'bursts': [
    {'asked_db': -6, 'kind': 'ladder', 'outcome': 'completed', 'level': 1,
     'verdict': {'step': 'abrupt', 'error_db': [1.0]},
     'reasons': ['Resonance 1 moved 2.22 percent in one step.']}]}
header['climb']['exposure'] = [e for e in header['climb']['exposure'] if e.get('burst', 0) == 0]
header['content_hash'] = content_hash(header)
ArticleModel(header, given.block).read()  # a model the format refuses stops here
project = Project('Bracket')
project.add('Example Bracket Model', ArticleModel(header, given.block))
project.save(climbed)
with h5py.File(altered, 'r+') as f:
    block = f['objects/0000/block']
    block[100] = block[100] ^ 1
`, GOLDEN, bare, altered, climbed], { cwd: ROOT, env: ENV, stdio: 'inherit' });

// ---- the services -----------------------------------------------------------------------------
const [analysisPort, shellPort] = [await freePort(), await freePort()];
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
const url = (theme) => `http://127.0.0.1:${shellPort}/?control=none&analysis=ws://127.0.0.1:${analysisPort}/&theme=${theme}#signals`;

const browser = await chromium.launch({ channel: 'chrome', headless: !HEADED });
let failed = null;
let page = null;
const wrong = [];
try {
	const ctx = await browser.newContext({ viewport: { width: 1440, height: 1000 }, permissions: ['clipboard-read', 'clipboard-write'] });
	page = await ctx.newPage();
	page.on('pageerror', (e) => wrong.push(String(e)));
	// what the desktop app's file dialog answers, and its questions agreed to
	await page.addInitScript(() => {
		globalThis.__TAURI__ = { dialog: { open: async () => globalThis.localStorage.getItem('e2e.pick'), ask: async () => true, save: async () => null } };
	});
	const pick = (file) => page.evaluate((f) => localStorage.setItem('e2e.pick', f), file);
	const select = async () => {
		await waitFor('the model in the tree', () => tid(page, 'object-Example Bracket Model').isVisible());
		await tid(page, 'object-Example Bracket Model').click();
	};
	/** Run one of the project's own actions, Import or Open, from the action table. */
	const act = async (name) => {
		await tid(page, 'project-select').click();
		await page.locator('aside.actions').getByText(name, { exact: true }).first().click();
	};
	const connected = () => waitFor('the analysis service in the shell', async () => (await tid(page, 'conn-analysis').getAttribute('data-status')) === 'open');

	/** The top bar's theme button, pressed until the shell is in `theme`. */
	const themed = async (theme) => {
		for (let i = 0; i < 3 && (await page.evaluate(() => document.documentElement.getAttribute('data-theme'))) !== theme; i++) await tid(page, 'theme-toggle').click();
	};

	await page.goto(url('light'));
	await connected();

	// ---- 1 ----
	await pick(path.join(model, 'model.json'));
	await act('Import');
	await select();
	await waitFor('the page', () => tid(page, 'model-identity').isVisible());
	await waitFor('the plots', async () => (await page.locator('[data-testid="model-plot"] canvas').count()) >= 3);
	check('the tree says what the model holds', (await text(page, 'object-Example Bracket Model')).includes('Example Bracket, 3 gauges, 2 drives, 2 levels'));
	check('the page says what it is of', (await text(page, 'model-identity')).includes('Example Bracket, EB-100, revision A'));
	check('it says how it was made', (await text(page, 'model-identity')).includes('By Model Finder, on the simulator'));
	check('it shows the whole hash', (await text(page, 'model-hash')) === HASH);
	await tid(page, 'model-copy-hash').click();
	await waitFor('the copy', async () => (await page.locator('.hash [role="status"]').textContent()) === 'Copied.');
	check('the hash is on the clipboard', (await page.evaluate(() => navigator.clipboard.readText())) === HASH);
	check('the last verdict is on the title line', (await text(page, 'model-verdict')) === 'Drifted');
	const checks = await page.locator('[data-testid="model-check"]').evaluateAll((els) => els.map((e) => `${e.dataset.verdict}:${e.querySelector('[data-mark]').dataset.mark}`));
	check('each check has its verdict and its shape', checks.join() === 'current:pass,current:pass,drifted:warn,compared_only:compared', checks.join());
	check('no test has used it, and the page says so', (await text(page, 'model-used')).includes('No test has run from this model.'));
	const legend = await text(page, 'model-plot');
	check('the legend names each level and its line style', /Level 0, -13\.7 dB\s*solid/.test(legend) && /Level 1, -5\.7 dB\s*dashed/.test(legend), legend.slice(0, 120));
	check('the resonance is drawn and tabled', (await tid(page, 'model-tracks').isVisible()) && (await text(page, 'model-resonances')).includes('-2.00 Hz (-2.08%)'));
	check('the time driven is totalled', (await text(page, 'model-exposure')).includes('16.5 s'));
	check('a carried direction is said', (await text(page, 'model-directions')).includes('20 from level 0'));

	// ---- 2 ----
	await tid(page, 'model-level-0').click();
	check('a level can be taken off', (await tid(page, 'model-level-0').getAttribute('aria-pressed')) === 'false' && (await text(page, 'model-level-0')).includes('Hidden'));
	await tid(page, 'model-levels-all').click();
	await tid(page, 'model-gauge').selectOption('3');
	await tid(page, 'model-drive').selectOption('5');
	await waitFor('the other gauge and drive', async () => (await page.locator('[data-testid="model-plot"] canvas').count()) >= 3 && (await text(page, 'model-plot')).includes('Tip / Shaker 2'));
	check('another gauge and drive are drawn', true, (await text(page, 'model-plot')).slice(0, 60));

	for (const theme of ['light', 'dark']) {
		await themed(theme);
		check(`the ${theme} theme is on`, (await page.evaluate(() => document.documentElement.getAttribute('data-theme'))) === theme);
		await shot(page, `page_${theme}`);
		await page.setViewportSize({ width: 1440, height: 2750 });
		await shot(page, `whole_${theme}`);
		await page.setViewportSize({ width: 1440, height: 1000 });
	}

	// ---- 3 and 4 ----
	for (const [file, name, see] of [[bare, 'no_resonances', 'model-no-resonances'], [altered, 'refused', 'model-refused']]) {
		await pick(file);
		await act('Open');
		if (name === 'no_resonances') {
			// the imported model was never saved: the app asks in a box of its own before it goes
			await waitFor('the question about the unsaved project', () => tid(page, 'ask').isVisible());
			check('Open asks before it lets unsaved changes go', /has unsaved changes, and opening .* replaces it/.test(await text(page, 'ask-text')), await text(page, 'ask-text'));
			await tid(page, 'ask-ok').click();
		}
		await waitFor(`the ${name} project`, async () => {
			if (!(await tid(page, see).isVisible())) await tid(page, 'object-Example Bracket Model').click();
			return tid(page, see).isVisible();
		});
		if (name === 'refused') {
			check('an altered model is refused with the reason', /not what was written/.test(await text(page, see)), (await text(page, see)).slice(0, 160));
			const left = (await Promise.all(['model-identity', 'model-hash', 'model-plot', 'model-ledger', 'model-verdict', 'model-exposure'].map((id) => count(page, id)))).reduce((a, b) => a + b, 0);
			check('and nothing else of it is shown', left === 0);
		} else {
			check('a model with no resonance table says so', (await text(page, see)).includes('This model has no resonance table.'));
			check('and draws no plot for it', (await count(page, 'model-tracks')) === 0 && (await count(page, 'model-resonances')) === 0);
			check('one that was never checked says so', (await count(page, 'model-ledger-none')) === 1);
		}
		for (const theme of ['dark', 'light']) {
			await themed(theme);
			await shot(page, `${name}_${theme}`);
		}
	}

	// ---- 5 ----
	await pick(climbed);
	await act('Open');
	await waitFor('the climbed model', async () => {
		if (!(await tid(page, 'model-climb').isVisible())) await tid(page, 'object-Example Bracket Model').click();
		return tid(page, 'model-climb').isVisible();
	});
	const jumped = await text(page, 'model-climb');
	check('a jump is named by its level, by both levels it was asked for and by what it reached', /Level 1, asked -6\.0 dB from the run's ceiling \(-[\d.]+ dB from the highest test\), reached -5\.7 dB: Resonance 1 moved 2\.22 percent in one step\./.test(jumped), jumped.slice(0, 400));
	check('and says that the level did not find the resonance itself', jumped.includes('Its own peak was not found at this level, so the movement is read from the response around it.'));
	check('as the table does', /1 1 -5\.7 dB Not found at this level/.test(await text(page, 'model-resonances')) || (await count(page, 'model-mode-missing')) === 1);
	check('with what it can mean', (await text(page, 'model-not-found')).startsWith('Not found: resonance 1 at level 1. There it moved too far to follow, flattened out or left the band.'));
	const folded = async () => [await tid(page, 'project-tree-back').isVisible(), await tid(page, 'action-table-back').isVisible()].join();
	for (const [width, height] of [[1440, 900], [1100, 700]]) {
		await page.setViewportSize({ width, height });
		await tid(page, 'model-tracks').scrollIntoViewIfNeeded();
		await page.waitForTimeout(500);
		const at = await tid(page, 'model-tracks').evaluate((el) => {
			const rows = [...el.querySelectorAll('*')].filter((e) => !e.children.length && /^Resonance \d+/.test(e.textContent.trim())).map((e) => e.getBoundingClientRect());
			return { names: rows.length, bottom: Math.max(...rows.map((r) => r.bottom)), next: el.nextElementSibling.getBoundingClientRect().top, plot: el.querySelector('canvas').getBoundingClientRect().height };
		});
		check(`every resonance is named over the words below, at ${width}`, at.names >= 15 && at.bottom <= at.next && at.plot >= 120, JSON.stringify(at));
		check(`the tree and the actions are ${width < 1300 ? 'folded' : 'there'} at ${width}`, (await folded()) === (width < 1300 ? 'true,true' : 'false,false'), await folded());
		for (const theme of ['dark', 'light']) {
			await themed(theme);
			await tid(page, 'model-tracks').scrollIntoViewIfNeeded();
			await shot(page, `resonances_${width}_${theme}`);
			await tid(page, 'model-climb').scrollIntoViewIfNeeded();
			await shot(page, `climb_${width}_${theme}`);
		}
	}
	const wide = await page.locator('main.shown').evaluate((el) => el.getBoundingClientRect().width);
	check('the page has the screen at 1100', wide > 900, `${wide}`);
	await tid(page, 'project-tree-back').focus();
	await page.keyboard.press('Enter');
	const focus = () => page.evaluate(() => document.activeElement?.getAttribute('data-testid'));
	await waitFor('the tree', () => tid(page, 'object-Example Bracket Model').isVisible());
	check('the tree opens by the keyboard, which goes to what folds it', (await focus()) === 'project-tree-away', await focus());
	await shot(page, 'tree_open_1100');
	await tid(page, 'project-tree-away').focus();
	await page.keyboard.press('Enter');
	await waitFor('the tree folded', async () => (await folded()) === 'true,true');
	check('and folds by it, which comes back to what opens it', (await focus()) === 'project-tree-back', await focus());
	await page.setViewportSize({ width: 1440, height: 1000 });
	await waitFor('the tree at the full width', async () => (await folded()) === 'false,false');
	check('nothing went wrong in the page', wrong.length === 0, wrong.join('; '));
} catch (err) {
	failed = err;
	if (page) await shot(page, 'failed').catch(() => {});
} finally {
	await browser.close();
	stopAll();
	fs.rmSync(DATA, { recursive: true, force: true });
}
console.log(`${results.filter((r) => r.ok).length} of ${results.length} checks passed; ${shots.length} screenshots in ${SHOTS}`);
if (failed) {
	console.error(failed);
	process.exit(1);
}
process.exit(0);
