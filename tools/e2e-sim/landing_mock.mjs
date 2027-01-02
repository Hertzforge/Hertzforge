// The start of a session, driven through the installed Chrome on the shell's own mock services, so it
// needs no build and no Python: the landing page, the New Project form, Project Details, and the name
// an unnamed project is asked for.
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/landing_mock.mjs [--shots <dir>] [--prefix <name>] [--headed]
//
// Nothing the mock answers is a measurement. Not part of `npm test`.
//
// 1. The landing page: what leads, the projects opened lately with what each is now, one whose file is
//    gone taken off the list, the work kept from another session, the keyboard, and a narrow window.
// 2. New Project: the name it needs, the file made at once, a name already taken, and what the project
//    fills in: the operator's question gone, a new test's run record filled where it is empty.
// 3. A reload: the project where one was chosen, the landing page where none was.
// 4. Project Details, and File > New over a project with unsaved work.
// 5. Start Without a Name: a run to its end is not interrupted, then the name is asked for once; the
//    first save asks for it in a form.
// 6. An address that names a package opens there.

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
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-landing'));
fs.mkdirSync(SHOTS, { recursive: true });
const { shot, shots } = screenshots(SHOTS, flag('--prefix') ?? 'landing');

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
const focused = (page) => page.evaluate(() => document.activeElement?.getAttribute('data-testid'));
const gone = (page, id) => waitFor(`${id} to go`, async () => (await page.locator(`[data-testid="${id}"]`).count()) === 0, 10_000);

const shellPort = await freePort();
children.push(spawn(process.execPath, [path.join(ROOT, 'ui', 'node_modules', 'vite', 'bin', 'vite.js'), 'dev', '--host', '127.0.0.1', '--port', String(shellPort), '--strictPort'], { cwd: path.join(ROOT, 'ui'), stdio: 'ignore' }));
await waitFor('the shell dev server', async () => (await fetch(`http://127.0.0.1:${shellPort}/`)).ok);
const URL_ = `http://127.0.0.1:${shellPort}/?mock=1&mock_speed=10`;

const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !args.includes('--headed') });
const wrong = [];
async function opened({ hash = '', theme = 'dark', width = 1440, more = '' } = {}) {
	const ctx = await browser.newContext({ viewport: { width, height: 900 } });
	const page = await ctx.newPage();
	page.setDefaultTimeout(10_000);
	page.on('pageerror', (e) => wrong.push(String(e)));
	// a question of the shell's own is answered by the script; leaving a page with unsaved work is not held up
	page.on('dialog', (d) => void d.accept());
	await page.goto(`${URL_}&theme=${theme}${more}${hash}`);
	return page;
}
const past = (page) => page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);

let failed = null;
let page = null;
try {
	// ---- 1. the landing page --------------------------------------------------------------------
	page = await opened();
	await tid(page, 'landing').waitFor({ timeout: 60_000 }); // the dev server's first build
	await waitFor('what the files are now', async () => /tests/.test(await words(page, 'landing-recent')));
	const recent = page.locator('[data-testid="landing-recent-open"]');
	check('the landing page lists the projects opened lately', (await recent.count()) === 3, await words(page, 'landing-recent'));
	check('no package, no project pane and no question of who is there are shown with it', (await page.locator('[data-testid="package-menu"], [data-pane], [data-testid="notice-who"]').count()) === 0);
	check('a file that is gone says so and cannot be opened', (await words(page, 'landing-problem')) === 'The file is not there.' && (await recent.nth(2).isDisabled()));
	check('work kept from another session is offered', /Slip Table Checkout was not saved/.test(await words(page, 'notice-recovery')));
	check('nothing runs past the window', (await past(page)) <= 0);
	await shot(page, 'start_dark');
	await tid(page, 'landing-forget').click();
	check('it is taken off the list, and the focus stays in the list', (await recent.count()) === 2 && (await focused(page)) === 'landing-recent-open', String(await focused(page)));

	// ---- 2. a new project -----------------------------------------------------------------------
	await tid(page, 'landing-new').focus();
	await page.keyboard.press('Enter');
	check('New Project opens its form with the focus on the name', (await focused(page)) === 'project-form-name');
	await page.keyboard.press('Escape');
	await gone(page, 'project-form');
	check('Escape closes it and gives the focus back', (await focused(page)) === 'landing-new');
	await page.keyboard.press('Enter');
	await tid(page, 'project-form-submit').click();
	check('a name is needed, and nothing else', /Give the project a name/.test(await words(page, 'project-form-name-wrong')) && (await focused(page)) === 'project-form-name');
	await tid(page, 'project-form-name').fill('Bracket Qual');
	await tid(page, 'project-form-folder').fill('/Projects/Bracket');
	await tid(page, 'project-form-article').fill('Bracket');
	await tid(page, 'project-form-part').fill('AB-1042');
	await tid(page, 'project-form-serial').fill('003');
	await tid(page, 'project-form-operator').fill('A. Person');
	check('the form says the file it makes', (await words(page, 'project-form-where')).startsWith('Creates Bracket Qual.hforge now'));
	await shot(page, 'new_dark');
	await tid(page, 'project-form-submit').click();
	check('a file that is there is not written over', /already has a file named/.test(await words(page, 'project-form-refused')) && (await tid(page, 'project-form-open-taken').isVisible()));
	await tid(page, 'project-form-name').fill('Bracket Qual B');
	await tid(page, 'project-form-submit').click();
	await gone(page, 'landing');
	check('the project is there with its file', /Bracket Qual B Saves to \/Projects\/Bracket\/Bracket Qual B\.hforge/.test(await words(page, 'project-select')), await words(page, 'project-select'));
	check('who is at the station is not asked: the project says', (await page.locator('[data-testid="notice-who"]').count()) === 0 && (await words(page, 'station-who')) === 'A. Person');
	await tid(page, 'rail-acquire').click();
	await tid(page, 'test-type-random').click();
	await tid(page, 'tab-record').click();
	check("a new test's run record has the operator and the article", (await tid(page, 'rec-article').inputValue()) === 'Bracket, part number AB-1042, serial number 003' && (await tid(page, 'rec-operator').inputValue()) === 'A. Person', await tid(page, 'rec-article').inputValue());

	// ---- 3. a reload ----------------------------------------------------------------------------
	check('the address names the package', new URL(page.url()).hash.startsWith('#acquire'), new URL(page.url()).hash);
	await page.reload();
	await tid(page, 'package-menu').waitFor();
	check('a reload does not come back to the landing page', (await page.locator('[data-testid="landing"]').count()) === 0);
	await page.context().close();
	// the service takes its time to say whether this page had a project open
	const slow = { more: '&mock_claim=8000' };
	page = await opened(slow);
	await tid(page, 'awaited').waitFor();
	check('until the service says whether a project was open, the landing page is not there', (await page.locator('[data-testid="landing"]').count()) === 0, await words(page, 'awaited'));
	await waitFor('the analysis service', async () => /Looking for the project/.test(await words(page, 'awaited')));
	check('and New, Open and Import are off', (await tid(page, 'project-new').isDisabled()) && (await tid(page, 'project-open').isDisabled()) && (await tid(page, 'project-import').isDisabled()));
	await tid(page, 'notice-bringing').waitFor({ timeout: 15_000 });
	check('a wait that lasts is said once, by the frame', (await words(page, 'awaited')) === '', await words(page, 'notice-bringing'));
	await shot(page, 'awaited_dark');
	await tid(page, 'landing').waitFor({ timeout: 15_000 });
	check('once it says there was none, the landing page comes', (await page.locator('[data-testid="awaited"]').count()) === 0 && !(await tid(page, 'landing-open').isDisabled()));
	await page.context().close();
	page = await opened({ ...slow, hash: '#acquire' });
	await tid(page, 'notice-bringing').waitFor({ timeout: 15_000 });
	check('an address with a package says it in the same notice, with New and Open off', (await tid(page, 'project-new').isDisabled()) && (await tid(page, 'panel-open').isDisabled()), await words(page, 'notice-bringing'));
	await page.context().close();
	page = await opened({ theme: 'light' });
	await tid(page, 'landing').waitFor();
	await page.reload();
	await tid(page, 'landing').waitFor();
	check('a reload before anything was chosen does', new URL(page.url()).hash === '');
	await shot(page, 'start_light');

	// ---- 4. its details, and File > New ---------------------------------------------------------
	await page.locator('[data-testid="landing-recent-open"]').first().click();
	await gone(page, 'landing');
	check('a recent project opens', /Bracket Qual/.test(await words(page, 'project-select')));
	await tid(page, 'pane-menu-project').click();
	await tid(page, 'project-menu-details').click();
	check('Project Details has what the project says', (await tid(page, 'project-form-part').inputValue()) === 'AB-1042');
	await tid(page, 'project-form-serial').fill('004');
	await shot(page, 'details_light');
	await tid(page, 'project-form-submit').click();
	await gone(page, 'project-form');
	await tid(page, 'project-unsaved').waitFor();
	check('a change of them is not saved by itself', true);
	await tid(page, 'pane-menu-project').click();
	await tid(page, 'project-menu-new').click();
	await tid(page, 'project-form-name').fill('Next');
	await tid(page, 'project-form-folder').fill('');
	await tid(page, 'project-form-submit').click();
	await waitFor('the new project', async () => /^Next/.test(await words(page, 'project-select')) || (await tid(page, 'ask').isVisible()));
	if (await tid(page, 'ask').isVisible()) await tid(page, 'ask-ok').click();
	await waitFor('the new project', async () => /^Next Not saved yet/.test(await words(page, 'project-select')));
	check('File > New asks with the same form, and what is not saved is asked about', true);
	await page.context().close();

	// ---- 5. without a name ----------------------------------------------------------------------
	page = await opened({ width: 1280 });
	await tid(page, 'landing-unnamed').click();
	await gone(page, 'landing');
	await tid(page, 'station-unnamed').click();
	await tid(page, 'rail-acquire').click();
	await tid(page, 'test-type-random').click();
	if (await tid(page, 'claim').isVisible()) await tid(page, 'claim').click();
	await waitFor('the setup to be checked', () => tid(page, 'act-apply').isEnabled());
	await tid(page, 'act-apply').click();
	await waitFor('the setup applied', async () => (await tid(page, 'run-state').getAttribute('data-state')) === 'configured');
	await tid(page, 'proceed-to-run').click();
	await waitFor('Arm', () => tid(page, 'act-arm').isEnabled());
	check('nothing is asked before Arm', (await page.locator('[data-testid="notice-name"], [data-testid="project-form"]').count()) === 0);
	await tid(page, 'act-arm').click();
	await waitFor('Start', () => tid(page, 'act-start').isEnabled());
	await tid(page, 'act-start').click();
	await waitFor('the run', () => tid(page, 'act-abort').isEnabled());
	await page.keyboard.press('ControlOrMeta+s');
	await page.waitForTimeout(300);
	check('a save during the run shows no form over it', (await page.locator('[data-testid="project-form"]').count()) === 0 && (await tid(page, 'act-abort').isVisible()));
	await tid(page, 'act-abort').click();
	await tid(page, 'project-form').waitFor();
	check('the save that waited asks for the name once the run has ended', (await tid(page, 'project-form').getAttribute('data-kind')) === 'name');
	await shot(page, 'name_after_run');
	await tid(page, 'project-form-name').fill('Checkout');
	await tid(page, 'project-form-folder').fill('/Projects/New');
	await tid(page, 'project-form-submit').click();
	await gone(page, 'project-form');
	check('the operator is still on the run screen', new URL(page.url()).hash.startsWith('#acquire/random'), new URL(page.url()).hash);
	await page.context().close();

	// ---- 6. an address, and a narrow window -----------------------------------------------------
	page = await opened({ hash: '#report' });
	await tid(page, 'package-menu').waitFor();
	check('an address that names a package opens there', (await page.locator('[data-testid="landing"]').count()) === 0);
	await page.context().close();
	page = await opened({ width: 760, theme: 'light' });
	await tid(page, 'landing-new').click();
	check('in a narrow window nothing runs past its side', (await past(page)) <= 0, `${await past(page)} px`);
	await shot(page, 'narrow');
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
