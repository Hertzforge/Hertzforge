// A component's test specification, derived in the shell's Specify workspace: the flow of
// `examples/specify_component/derive_one_axis.py` driven through the forms a person fills in, on
// the real analysis service. Every record is simulated (`component_system.py`).
//
//   npm --prefix tools/e2e-sim ci
//   node tools/e2e-sim/specify_component.mjs [--python <python with hertzforge installed>]
//                                            [--shots <dir>] [--prefix <word>] [--headed]
//
// It starts the analysis service (`python -m hertzforge serve`) and the shell's dev server, each on
// a free port of this computer, and stops both. There is no control service: the page is about
// stored data. The system's own environment, with its flights and lab test screened and reduced, is
// made by the example's module and opened as a project file; everything of the component is done on
// the screen. A step the screen cannot do fails the walk. About two minutes. Not part of
// `npm --prefix ui test`.
//
// 1. At Sources: the component is declared, what stood in its place is said of each record, and the
//    gauges are a region.
// 2. The map: what each band could use is shown, the map is made by three routes, and it is
//    checked against the second lab run.
// 3. The component's own environment is made through the map, and one axis of it is taken.
// 4. The limit, the profile, the allowance for the map, the margin and the check of the station.
// 5. An assumption is added, the specification is issued with what is open, and its sheet is made:
//    it has the caution of Screen Data, and the page says who issued it.
//
// A screenshot at each step: `<prefix>_<number>_<name>.png` (prefix `specify_component`).

import { chromium } from 'playwright-core';
import { execFileSync, spawn } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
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
const PYTHON = flag('--python') ?? process.env.HERTZFORGE_PYTHON ?? (process.platform === 'win32' ? 'python' : 'python3');
const SHOTS = path.resolve(flag('--shots') ?? path.join(os.tmpdir(), 'hertzforge-e2e-specify-component'));
const HEADED = args.includes('--headed');
const PREFIX = flag('--prefix') ?? 'specify_component';
fs.mkdirSync(SHOTS, { recursive: true });
const DATA = fs.mkdtempSync(path.join(os.tmpdir(), 'hertzforge-e2e-specify-component-data-'));
const ENV = { ...process.env, HERTZFORGE_DATA_ROOT: DATA, PYTHONPATH: path.join(ROOT, 'src') };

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
const squeezed = (words) => (words ?? '').replace(/\s+/g, ' ').trim();
const { shot, shots } = screenshots(SHOTS, PREFIX);

// ---- the system, as a project file ------------------------------------------------------------
const file = path.join(DATA, 'bench.hforge');
const { mounts, beam, gauges, matrices } = JSON.parse(execFileSync(PYTHON, ['-c', `
import json, sys
sys.path.insert(0, sys.argv[1])
import derive_one_axis as job
# one simulated flight has a spike, so that Screen Data has something to caution of
flights = job.made_up.System.flights
def with_a_spike(system, project):
    flights(system, project)
    held = project['Flight 2']
    held.ordinate[0, 30000] += 14 * held.ordinate[0].std()
job.made_up.System.flights = with_a_spike
session = job.Session('Bench')
system = job.system_records(session)
session.project.save(sys.argv[2])
print(json.dumps({'mounts': list(map(int, system.mounts)), 'beam': int(system.beam),
                  'gauges': system.gauges, 'matrices': job.matrices(session)}))
`, path.join(ROOT, 'examples', 'specify_component'), file], { cwd: ROOT, env: ENV, encoding: 'utf-8' }).trim().split('\n').at(-1));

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

// the browser HERTZFORGE_CHROME names, else the installed Chrome
const browser = await chromium.launch({ ...(process.env.HERTZFORGE_CHROME ? { executablePath: process.env.HERTZFORGE_CHROME } : { channel: 'chrome' }), headless: !HEADED });
let failed = null;
let page = null;
const wrong = [];
try {
	const ctx = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
	page = await ctx.newPage();
	page.setDefaultTimeout(20_000);
	page.on('pageerror', (e) => wrong.push(String(e)));
	// what the desktop app's file dialog answers, and its questions agreed to
	await page.addInitScript((picked) => {
		globalThis.__TAURI__ = { dialog: { open: async () => picked, ask: async () => true, save: async () => null } };
	}, file);

	const tid = (id) => page.locator(`[data-testid="${id}"]`).first();
	const text = async (id) => squeezed(await tid(id).textContent());
	const seen = (id) => tid(id).isVisible();
	let number = 0;
	const pictured = (name) => shot(page, `${String(++number).padStart(2, '0')}_${name}`);
	const idle = () => waitFor('the workspace to be idle', async () => (await tid('stages').getAttribute('aria-busy')) !== 'true' && !(await seen('waits-for-stages')) && !(await seen('specify-progress')), 120_000);

	/** Go to a stage by its name. */
	const stage = async (name) => {
		await idle();
		await page.locator('[data-testid^="stage-"]', { has: page.locator('.name', { hasText: new RegExp(`^${name}$`) }) }).first().click();
	};
	/** Open the form of an operation at the stage on show, by its title and the heading it is under. */
	const COMPONENT = 'A component of the system';
	const open = async (title, heading) => {
		await idle();
		const picker = tid('operation-picker');
		const found = await picker.evaluate((el, words) => {
			const option = [...el.querySelectorAll('option')].find((each) => each.textContent.trim() === words);
			return option ? { value: option.value, under: option.closest('optgroup')?.label ?? '' } : null;
		}, title);
		check(`${title} is offered`, !!found);
		if (heading) check(`${title} is under ${heading}`, heading === found.under, found.under);
		await picker.selectOption(found.value);
		await waitFor(`the form of ${title}`, async () => (await text('form-title')) === title);
	};
	/** A field of the form, by the name its operation gives it. */
	const param = (name) => tid(`param-${name}`);
	/** Fill in one field of the form, whatever it is drawn as. */
	const fill = async (name, value) => {
		const field = param(name);
		await field.waitFor({ state: 'visible' });
		const kind = await field.evaluate((el) => (el.matches('select') ? 'select' : el.matches('input[type="checkbox"]') ? 'switch' : el.matches('input, textarea') ? 'text' : 'choices'));
		if (kind === 'select') await field.selectOption(value);
		else if (kind === 'switch') await field.setChecked(value, { force: true });
		else if (kind === 'text') await field.fill(String(value));
		else await tid(`param-${name}-${value}`).click();
	};
	const filled = async (values) => {
		for (const [name, value] of Object.entries(values)) await fill(name, value);
	};
	/** Press Preview or Apply, and wait for the result: a refusal fails the walk in its own words. */
	const pressed = async (button, title) => {
		await idle();
		if (await seen('specify-result-close')) await tid('specify-result-close').click();
		await waitFor(`${title} to be ready to run`, async () => (await tid(button).isEnabled()) && (await tid(button).getAttribute('aria-disabled')) !== 'true');
		await tid(button).click();
		await waitFor(`what ${title} gives`, async () => {
			const gone = (await seen('specify-error')) || (await seen('specify-stopped'));
			return gone || ((await seen('specify-result')) && !(await seen('specify-progress')));
		}, 180_000);
		const said = (await seen('specify-error')) ? await text('specify-error') : (await seen('specify-stopped')) ? await text('specify-stopped') : '';
		check(`${title}: ${button === 'specify-apply' ? 'applied' : 'previewed'}`, !said, said);
		await idle();
		return text('specify-result');
	};
	/** Take every field matrix the form offers, from the choices under it: no run of the lab, no time history. */
	const offeredMatrices = async () => {
		const choices = tid('param-records-choices');
		if (!(await choices.evaluate((el) => el.open))) await choices.locator('summary').click();
		await tid('param-records-all').click();
		const held = (await param('records').inputValue()).split('\n');
		check('the field matrices are offered, and nothing else', held.join() === matrices.filter((each) => each.startsWith('Flight')).join(), held.join());
	};
	const applied = (title) => pressed('specify-apply', title);
	const previewed = (title) => pressed('specify-preview', title);

	await page.goto(`http://127.0.0.1:${shellPort}/?control=none&analysis=ws://127.0.0.1:${analysisPort}/&theme=light#signals`);
	await waitFor('the analysis service in the shell', async () => (await tid('conn-analysis').getAttribute('data-status')) === 'open');
	await tid('project-select').click();
	await page.locator('aside.actions').getByText('Open', { exact: true }).first().click();
	await waitFor('the project', () => seen('object-Box'));
	await page.evaluate(() => (location.hash = '#specify'));
	await waitFor('the stages', () => seen('stage-1'));

	// ---- 1 ----
	await stage('Sources');
	await pictured('sources');
	await open('Declare Component', COMPONENT);
	await filled({ name: 'Bench', geometry: 'Box', interface_points: mounts.join('\n'), response_points: String(beam) });
	await pictured('declare_component');
	await applied('Declare Component');
	await pictured('declared');

	for (const [source, stood] of [['Flight 1', 'component'], ['Flight 2', 'component'], ['Flight 3', 'component'], ['Lab Run 1', 'same_design'], ['Lab Run 2', 'same_design']]) {
		await open("Say What Stood in the Component's Place", COMPONENT);
		await filled({ component: 'Bench', source, stood });
		if (source === 'Flight 1') await pictured('what_stood');
		await applied("Say What Stood in the Component's Place");
	}
	await pictured('stood');

	await open('Declare Region');
	await filled({ name: 'Box Gauges', channels: gauges.join('\n') });
	await applied('Declare Region');
	await pictured('region');

	// ---- 2 ----
	await open('Make Map to Component', COMPONENT);
	const map = { name: 'Box to Bench', component: 'Bench', region: 'Box Gauges', geometry: 'Box', give: 'interface_points', shapes: 'Model Shapes', shapes_of: 'model', nearest: 8, frfs: 'Lab Run 1 H1 FRFs' };
	await filled(map);
	await offeredMatrices();
	await pictured('map_form');
	const shown = await previewed('Make Map to Component');
	check('before it is made, what each band could use is shown', /Suggested/.test(shown), shown.slice(0, 200));
	await pictured('map_suggested');
	await tid('take-bands').click();
	const taken = await param('bands').inputValue();
	check('the bands suggested go in the form with one press', /^[\d.]+-[\d.]+: \w+(\n[\d.]+-[\d.]*: \w+)+$/.test(taken), taken);
	await pictured('map_bands_taken');
	const ofTaken = await previewed('Make Map to Component');
	check('a map of the bands suggested can be shown as they are', /What It Rests On/.test(ofTaken), ofTaken.slice(0, 200));
	await fill('bands', '20-60: rigid\n60-400: modal\n400-1000: measured');
	await previewed('Make Map to Component');
	await pictured('map_preview');
	await applied('Make Map to Component');
	await pictured('map_made');

	await open('Check Map Against the Lab Test');
	await filled({ map: 'Box to Bench', against: 'Lab Run 2', fitted_on: 'Lab Run 1 CPSDs' });
	await offeredMatrices();
	await pictured('check_form');
	const checked = await applied('Check Map Against the Lab Test');
	check('the check gives its error by band', /By Band/.test(checked), checked.slice(0, 200));
	await pictured('map_checked');

	// ---- 3 ----
	await open('Derive for a Component');
	await fill('map', 'Box to Bench');
	await previewed('Derive for a Component');
	await applied('Derive for a Component');
	const at = await tid('environment-picker').inputValue();
	check("the workspace goes to the component's environment", at !== 'System Life', at);
	const rests = await text('environment-rests');
	check('it says what it rests on', /System Life.*Bench.*Box to Bench/.test(rests), rests);
	const reached = await text('source-reached');
	check('each mapped record says the route of each band', /rigid-body map 20 to 60 Hz.*modal map.*measured map \(from simulated data\) 400 to 1000 Hz/.test(reached), reached);
	await pictured('at_component');
	await page.locator('[data-testid^="source-Flight 1"]').first().click();
	await waitFor('the mapped record to be drawn', () => seen('selected-mark'));
	const marked = await text('selected-mark');
	check('and so does its plot', /MAPPED, simulated, reached by a rigid-body map/.test(marked), marked);
	await pictured('mapped_record');
	// a saved map is picked in the tree of the project, and opens here
	await page.evaluate(() => (location.hash = '#signals'));
	await page.locator('[data-testid="object-Box to Bench"]').first().click();
	await waitFor('the bands of the saved map', () => page.getByText('What It Rests On').first().isVisible());
	const reading = await page.getByText('First elastic mode').first().boundingBox();
	const bands = await page.getByText('What It Rests On').first().boundingBox();
	check('what the map gives is read above its bands', !!reading && !!bands && reading.height > 8 && reading.y + reading.height < bands.y, JSON.stringify([reading, bands]));
	check('a saved map opens with its check by band', await page.getByText('Against Lab Run 2: By Band').first().isVisible());
	await pictured('saved_map');
	await page.evaluate(() => (location.hash = '#specify'));

	await stage('Combine');
	await open('Derive Single-Axis Specifications', COMPONENT);
	await fill('axes', 'Z');
	await previewed('Derive Single-Axis Specifications');
	await applied('Derive Single-Axis Specifications');
	const along = await tid('environment-picker').inputValue();
	check("the workspace goes to the axis's environment", along !== at, along);
	await pictured('one_axis');

	// ---- 4 ----
	await stage('Combine');
	await open('Combine Sources');
	await fill('statistic', 'P95/50');
	await previewed('Combine Sources');
	await applied('Combine Sources');
	await pictured('limit');

	await stage('Shape');
	await open('Shape Profile');
	await filled({ shape: 'lines', low: 20, high: 1000, max_breakpoints: 12 });
	await previewed('Shape Profile');
	await applied('Shape Profile');
	await pictured('profile');

	await stage('Margin and duration');
	await open('Add Expansion Allowance');
	await previewed('Add Expansion Allowance');
	await pictured('ladder');
	await filled({ allowance: '20-400: 1\n400-1000: 2', basis: 'Over the median error of the check in every band to 400 Hz. Above it the check has the force locations of the map' });
	await applied('Add Expansion Allowance');
	await pictured('allowance');
	await open('Add Margin');
	await filled({ margin_db: 3, reason: 'An example of a margin' });
	await applied('Add Margin');
	await pictured('margin');

	// ---- 5 ----
	await stage('Check and issue');
	await open('Check Feasibility');
	await filled({ acceleration: '1000 m/s²', stroke: '0.025 m', velocity: '1.8 m/s', force: '50000 N', moving_mass: '60 kg', force_is: 'rms' });
	await applied('Check Feasibility');
	await pictured('feasibility');

	await open('Add Assumption or Known Difference');
	await filled({ text: 'The flights were taken to load the box through its bottom corners, as the lab test did', by: 'Example Analyst' });
	await applied('Add Assumption or Known Difference');
	await pictured('assumption');

	// the list the sheet will carry is on the page, and a line is added to it and taken back there
	const list = tid('sheet-lines');
	const listed = async () => squeezed(await list.textContent());
	const reads = (what, words, there = true) => waitFor(what, async () => (await listed()).includes(words) === there, 60_000);
	await reads('the added line in the list of the sheet', 'taken to load the box through its bottom corners');
	check('the list of the sheet has the lines the findings say, with how many records', /\d+ lines the findings say/.test(await listed()) && /Of \d+ records/.test(await listed()));
	check('the added line says who added it', (await listed()).includes('Added by Example Analyst'));
	await tid('line-add').click();
	await tid('line-says').fill('The cable was left off');
	await tid('line-known').check();
	await tid('line-by').fill('Example Analyst');
	await tid('line-form').scrollIntoViewIfNeeded();
	await pictured('add_line');
	await tid('line-settle').click();
	await reads('the line added in the panel', 'The cable was left off');
	await list.scrollIntoViewIfNeeded();
	await pictured('sheet_lines');
	await list.getByRole('button', { name: /^Take back the line: The cable was left off/ }).click();
	await tid('line-settle').click();
	await reads('the line taken back', 'The cable was left off', false);
	check('a line is added to the sheet\'s list and taken back in place', true);

	await open('Issue Revision');
	await filled({ name: 'Bench Z Axis Random', by: 'Example Analyst' });
	if (await seen('issue-knowing')) await tid('issue-knowing').check();
	await pictured('issue_form');
	await applied('Issue Revision');
	await pictured('issued');

	await tid('make-sheet-here').click();
	await waitFor('the sheet in Report', () => page.getByText('Assumptions and Known Differences').first().isVisible(), 120_000);
	await pictured('sheet');
	const sheet = squeezed(await page.locator('main').first().textContent());
	check('the sheet carries the line that was added', sheet.includes('taken to load the box through its bottom corners'));
	check('the sheet says it is simulated', /simulated/i.test(sheet));
	check('the sheet says the spike Screen Data found, which held no issue', /In Flight 2 Screened, channel \S+ has 1 spike, [\d.]+ times the scatter around it/.test(sheet));
	await page.getByText(/has 1 spike, /).first().scrollIntoViewIfNeeded();
	await pictured('sheet_caution');
	const signed = sheet.split('Assumptions and Known Differences').at(-1);
	check('its list says once which records the lines hold for', signed.split('Each line holds for all 3 records').length === 2 && !signed.includes('Of 3 records'), signed.slice(0, 200));
	// the page says who issued the specification and when, and the report itself can still be issued
	const issued = await text('report-specification-issued');
	check('the page says who issued it and when', /^Bench Z Axis Random.*, revision A, was issued by Example Analyst on \d{4}-\d\d-\d\d \d\d:\d\d/.test(issued), issued);
	check('and offers to issue the report', await seen('report-issue'));
	await tid('report-specification-issued').scrollIntoViewIfNeeded();
	await pictured('report_issued');

	// the derivation's own report has a plot a check point, its two lines told apart by their markers
	await tid('report-template').selectOption('specify');
	await tid('report-generate').click();
	const key = page.locator('[data-testid="report-panel-lines"]', { hasText: 'Given by the map' }).first();
	await waitFor('the check points in the report', () => key.isVisible(), 120_000);
	const said = squeezed(await key.textContent());
	check('the check points say the marker of each line', /lab test, solid, circles.*Given by the map, dashed, squares/.test(said), said);
	await key.scrollIntoViewIfNeeded();
	await pictured('check_points');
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
