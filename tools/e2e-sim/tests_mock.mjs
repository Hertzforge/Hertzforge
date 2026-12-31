// The project's tests, driven through the installed Chrome on the shell's own mock services, so it
// needs no build and no Python: the tree arranged by test, New Test, Rename and Remove, Apply Setup
// saving into the test on screen, a run that ends adding itself, and what opens from the tree.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/tests_mock.mjs [--shots <dir>] [--prefix <name>] [--headed]
//
// Nothing the mock answers is a measurement. Not part of `npm test`.
//
// 1. The tree of a project with tests: its sections, every object once, how each run ended and where
//    it ran in words, and a long recording left in its folder brought in.
// 2. A test's row: its menu, its name, its removal asked with the service's words.
// 3. A setup opened from the tree is reviewed on its screen, and nothing is applied.
// 4. New Test, Apply Setup and a run: the setup, the table and the run are in the test, the operator
//    is still on the run screen, and nothing opens from the tree while the run is live.
// 5. Open in Analysis shows the run the project has, and adds none.

import { chromium } from 'playwright-core';
import { spawn } from 'node:child_process';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import { freePort, screenshots, waitFor } from './harness.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const args = process.argv.slice(2);
const flag = (name) => {
	const i = args.indexOf(name);
	return i >= 0 ? args[i + 1] : undefined;
};
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-tests'));
fs.mkdirSync(SHOTS, { recursive: true });
const { shot, shots } = screenshots(SHOTS, flag('--prefix') ?? 'tests');

const children = [];
process.on('exit', () => {
	for (const c of children) if (c.exitCode === null) c.kill('SIGTERM');
});
process.on('SIGINT', () => process.exit(130));

const results = [];
function check(name, ok, detail = '') {
	results.push({ name, ok, detail });
	console.log(`${ok ? 'pass' : 'FAIL'}  ${name}${detail ? `  (${detail})` : ''}`);
	if (!ok) throw new Error(`check failed: ${name} ${detail}`);
}
const tid = (page, id) => page.locator(`[data-testid="${id}"]`).first();
const words = async (page, id) => (await tid(page, id).innerText()).replace(/\s+/g, ' ').trim();
const gone = (page, id) => waitFor(`${id} to go`, async () => (await page.locator(`[data-testid="${id}"]`).count()) === 0, 10_000);

const shellPort = await freePort();
children.push(spawn(process.execPath, [path.join(ROOT, 'ui', 'node_modules', 'vite', 'bin', 'vite.js'), 'dev', '--host', '127.0.0.1', '--port', String(shellPort), '--strictPort'], { cwd: path.join(ROOT, 'ui'), stdio: 'ignore' }));
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok);
const URL_ = `http://127.0.0.1:${shellPort}/?mock=1&mock_speed=10`;

const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !args.includes('--headed') });
const wrong = [];
async function opened({ hash = '', theme = 'dark', width = 1440 } = {}) {
	const ctx = await browser.newContext({ viewport: { width, height: 900 } });
	const page = await ctx.newPage();
	page.setDefaultTimeout(10_000);
	page.on('pageerror', (e) => wrong.push(String(e)));
	// a question of the shell's own is answered by the script; leaving a page with unsaved work is not held up
	page.on('dialog', (d) => void d.accept());
	await page.goto(`${URL_}&theme=${theme}${hash}`);
	return page;
}
const past = (page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
/** A run's row by the test it is in and its place there. */
const row = (page, name) => page.locator(`[data-testid="object-${name}"]`);
const treeText = async (page) => (await page.locator('[data-testid="project-tree"]').innerText()).replace(/\s+/g, ' ');
const objects = async (page) => Number(/(\d+) object/.exec(await page.locator('[data-testid="project-panel"]').innerText())[1]);
async function openRuns(page) {
	const shut = page.locator('.row.run [data-testid^="expand-"]:not(.open)');
	while (await shut.count()) await shut.first().click();
}

let failed = null;
let page = null;
try {
	// ---- 1. the tree ----------------------------------------------------------------------------
	page = await opened();
	await tid(page, 'landing').waitFor({ timeout: 60_000 }); // the dev server's first build
	await page.locator('[data-testid="landing-recent-open"]').first().click();
	await tid(page, 'project-tree').waitFor();
	const sections = await page.locator('[data-testid="tree-section"]').allTextContents();
	check('the tree has the tests first, then each section by its name', sections.join(', ') === 'Tests, Runs in No Test, Specifications, Geometry and Models, Reports, Data', sections.join(', '));
	const first = (await tid(page, 'test-mock-x').innerText()).replace(/\s+/g, ' ').trim();
	check('a test says how many runs it has', /^Random, X Axis 3 runs$/.test(first), first);
	const runs = (await page.locator('.row.run').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim());
	check('a run says how it ended and where it ran, in words', /^Run 1 Aborted SIM .*\d:\d\d$/.test(runs[0]) && /^Run 2 Stopped SIM/.test(runs[1]) && /^Run 3 Complete SIM/.test(runs[2]) && /^Run 1 Complete HARDWARE/.test(runs[3]), runs.join(' | '));
	await shot(page, 'tree_dark');
	await openRuns(page);
	const names = await page.locator('[data-testid^="object-"]').evaluateAll((all) => all.map((e) => e.dataset.testid));
	check('every object of the project is listed once', names.length === new Set(names).size && names.length === (await objects(page)), `${names.length} rows`);
	const leftRow = page.locator('[data-testid^="left:"]');
	const left = (await leftRow.innerText()).replace(/\s+/g, ' ');
	check('a long recording left in its folder says its length and size', /inputs, left in the run folder 1 h, 4 channels, 2\.95 GB Bring In/i.test(left), left);
	await leftRow.locator('button').click();
	await waitFor('the recording', async () => (await leftRow.count()) === 0);
	check('Bring In puts it in the project, under its run', (await page.locator('[data-testid^="object-"]').count()) === names.length + 1 && /Unsaved/.test(await words(page, 'project-select')));
	check('nothing runs past the window', (await past(page)) <= 0);
	await shot(page, 'tree_open');

	// ---- 2. a test's row ------------------------------------------------------------------------
	await tid(page, 'test-mock-s').click();
	check('one click picks the test and opens nothing', (await tid(page, 'test-mock-s').getAttribute('aria-selected')) === 'true' && (await page.locator('[data-testid^="object-"][aria-selected="true"]').count()) === 0);
	await tid(page, 'test-menu-mock-s').click();
	await shot(page, 'test_menu');
	await tid(page, 'test-rename').click();
	await tid(page, 'test-name-field').fill('Fixture Survey');
	await page.keyboard.press('Enter');
	await waitFor('the new name', async () => /^Fixture Survey/.test(await words(page, 'test-mock-s')));
	await tid(page, 'test-menu-mock-s').click();
	await tid(page, 'test-remove').click();
	const question = await words(page, 'ask-text');
	check('removing a test asks with what goes and what stays', /^Fixture Survey holds 3 runs\. Removing it removes 9 objects from the project\. The runs' folders on the disk stay\.$/.test(question), question);
	await tid(page, 'ask-ok').click();
	await gone(page, 'test-mock-s');
	check('it is gone with its runs', !/Fixture Survey/.test(await treeText(page)));

	// ---- 3. a setup from the tree ---------------------------------------------------------------
	await row(page, 'Random Setup').dblclick();
	await tid(page, 'setup-file-random').waitFor();
	await tid(page, 'setup-asked').waitFor();
	check('a setup double-clicked waits on its own screen until this window may take it, and says why', /opens here as soon as this setup can take it/.test(await words(page, 'setup-asked')), await words(page, 'setup-asked'));
	await shot(page, 'setup_waits');
	await tid(page, 'setup-claim').click();
	await waitFor('the setup to be reviewed', async () => (await tid(page, 'setup-pending-open').isVisible()) || /saved in Bracket Qual/.test(await words(page, 'setup-in-project')));
	check('its differences are then shown before the draft takes it', await tid(page, 'setup-pending-open').isVisible());
	await shot(page, 'setup_review');
	await tid(page, 'setup-pending-open').click();
	await waitFor('the test on screen', async () => /^Random, X Axis, in Bracket Qual\. The setup has changes that Apply Setup saves\.$/.test(await words(page, 'setup-in-project')));
	// the project's operator and article went in the empty run record, which the saved setup had blank
	check('the screen says which test it is on, and that what the project filled in is not saved yet', true);
	check('the tree says where it is open', (await words(page, 'open-here')) === 'open here');
	await shot(page, 'setup');

	// ---- 4. a new test, its setup and its run ---------------------------------------------------
	await tid(page, 'new-test').click();
	await shot(page, 'new_test');
	await tid(page, 'new-test-random').click();
	await waitFor('the new test', async () => /^Random, in Bracket Qual\. Apply Setup saves the setup in it\.$/.test(await words(page, 'setup-in-project')));
	const id = (await page.locator('.row.test.on, .row.test').last().getAttribute('data-testid')).slice('test-'.length);
	const count = await objects(page);
	await waitFor('the setup to be checked', () => tid(page, 'act-apply').isEnabled());
	await tid(page, 'act-apply').click();
	await waitFor('the setup saved in the test', async () => /^Random, saved in Bracket Qual$/.test(await words(page, 'setup-in-project')));
	check('Apply Setup saves the setup and the channel table in the test on screen', (await objects(page)) === count + 2, `${count} then ${await objects(page)}`);
	await tid(page, 'proceed-to-run').click();
	await waitFor('Arm', () => tid(page, 'act-arm').isEnabled());
	await tid(page, 'act-arm').click();
	await waitFor('Start', () => tid(page, 'act-start').isEnabled());
	await tid(page, 'act-start').click();
	await waitFor('the run', () => tid(page, 'act-abort').isEnabled());
	const strip = tid(page, 'pane-open-project');
	if (await strip.isVisible()) await strip.click();
	const at = new URL(page.url()).hash;
	for (const name of ['Random Setup', 'Qual Random', 'Run Record']) {
		await row(page, name).dblclick();
		const said = await words(page, 'tree-said');
		check(`${name} opens nothing while the run is live, and the line names it`, new URL(page.url()).hash === at && said.startsWith(`${name === 'Run Record' ? 'The run' : name} is selected. It opens once the run has ended`), said);
	}
	await tid(page, `test-${id}`).dblclick();
	check('nor does a test, and none is started', new URL(page.url()).hash === at && !/is selected/.test(await words(page, 'tree-said')) && (await tid(page, 'new-test').getAttribute('aria-disabled')) === 'true', await words(page, 'tree-said'));
	await shot(page, 'live');
	await tid(page, 'act-abort').click();
	await waitFor('the run in the project', async () => /Added to Random as Run 1, in [^.]+\. The project is not saved yet\./.test(await words(page, 'run-in-project')));
	check('a run that ended adds itself, and the operator is still on its screen', new URL(page.url()).hash === at, await words(page, 'run-in-project'));
	const added = (await page.locator('.row.run').allInnerTexts()).map((t) => t.replace(/\s+/g, ' ').trim()).filter((t) => /^Run 1 Aborted SIM/.test(t));
	check('it is under its test, with how it ended', added.length === 2, added.join(' | '));
	await shot(page, 'run_added');

	// ---- 5. open in analysis --------------------------------------------------------------------
	const held = await objects(page);
	await tid(page, 'act-open-analysis').click();
	await waitFor('Analysis', async () => !new URL(page.url()).hash.startsWith('#acquire'));
	check('Open in Analysis picks the run the project has, and adds nothing', (await objects(page)) === held && (await page.locator('[data-testid^="object-"][aria-selected="true"]').count()) === 3);
	await shot(page, 'analysis');

	// ---- 6. save as, over another file ----------------------------------------------------------
	const was = await words(page, 'project-select');
	// the second of the mock's own files
	const deck = '/Projects/Deck/Deck Survey.hforge';
	await page.keyboard.press('ControlOrMeta+Shift+s');
	await tid(page, 'project-path').fill(deck);
	await tid(page, 'project-path').press('Enter');
	await tid(page, 'notice-changed-file').waitFor();
	const asks = await words(page, 'notice-changed-file');
	check('Save As over another file asks first, and nothing is written', /^Not saved\. .* already has a file named Deck Survey\.hforge\. Saving over it replaces what it holds\. Save As Save Over It Cancel$/.test(asks) && (await words(page, 'project-select')) === was, asks);
	await shot(page, 'save_over');
	await tid(page, 'notice-changed-file').getByRole('button', { name: 'Save Over It' }).click();
	await waitFor('the save', async () => !/Unsaved/.test(await words(page, 'project-select')));
	check('Save Over It writes it', (await page.locator('[data-testid="notice-changed-file"]').count()) === 0);

	await page.context().close();
	page = await opened({ theme: 'light', width: 1100 });
	await page.locator('[data-testid="landing-recent-open"]').first().click();
	await tid(page, 'project-tree').waitFor();
	await shot(page, 'tree_light');
	check('nothing went wrong in the page', wrong.length === 0, wrong.join('; '));
} catch (e) {
	failed = e;
	console.error(e);
	if (page) await shot(page, 'failed').catch(() => {});
} finally {
	await browser.close();
}
const n = results.filter((r) => r.ok).length;
console.log(`\n${n} of ${results.length} checks passed${failed ? '; stopped on a failure' : ''}. ${shots.length} screenshots in ${SHOTS}`);
process.exit(failed ? 1 : 0);
