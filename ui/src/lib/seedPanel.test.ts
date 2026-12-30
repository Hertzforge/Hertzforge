/**
 * (Rendered here, in the shell project, because the acquire folder's tests run in the runes
 * environment, which has no server render.) The seed panel, the wait before it, the restored
 * table's review and the run's verbs, as they are drawn.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import NumberField from '$lib/acquire/NumberField.svelte';
import RestoredTable from '$lib/acquire/RestoredTable.svelte';
import MmixPrediction from '$lib/acquire/mimomixed/MmixPrediction.svelte';
import MtwrStartWaits from '$lib/acquire/mimotwr/MtwrStartWaits.svelte';
import RunVerbs from '$lib/acquire/RunVerbs.svelte';
import { runActions } from '$lib/acquire/actions';
import MimoFeasibility from '$lib/acquire/mimo/MimoFeasibility.svelte';
import MimoRandomScreen from '$lib/acquire/mimo/MimoRandomScreen.svelte';
import MimoReferencePreview from '$lib/acquire/mimo/MimoReferencePreview.svelte';
import SeedPanel from '$lib/acquire/setupFiles/SeedPanel.svelte';
import type { SeedAnswer } from '$lib/acquire/setupFiles/seed';
import { bothSides } from '$lib/acquire/plots/present';
import { newRow } from '$lib/acquire/table';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';

/** A screen's source, with the line ends a Windows checkout gives it taken back to one character. */
const read = (path: string) => readFileSync(fileURLToPath(new URL(`./acquire/${path}`, import.meta.url)), 'utf8').replaceAll('\r\n', '\n');
const words = (html: string) => html.replace(/<!--[\s\S]*?-->/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ');
/** The declarations of the first rule whose selector is `selector`. */
const rule = (source: string, selector: string) => source.split(`\n\t${selector} {`)[1]?.split('}')[0] ?? '';

const answer = {
	module: 'mimo_random',
	sets: [],
	protective: [],
	imports: [],
	notes: ['Read at 4 controls.'],
	mapping: [{ number: 1, control: '1Z+', channel: 2, name: 'Base', matched: 'name', puts: ['its level'] }],
	origin: { object: 'Floor Spec', standing: { state: 'issued', words: 'Setup seeded from "Floor Spec", revision A, as issued.' } }
} as unknown as SeedAnswer;
const points = Array.from({ length: 396 }, (_, i) => `${i + 1} Hz, 0.01 g\u00b2/Hz`);
const vetting = { refused: null, changes: ['x'], said: [{ label: 'Reference', lines: points }], unsaid: [], lost: [], added: ['Averages: 32'], left: [], never: ['Control law, correction gain: 0.5'], unstated: { left: [], never: [] }, now: {}, heed: ['The alarm band is no narrower than the abort band.'], time: ['Time at full level: 60 s'], merged: {} };
const none = { onapply() {}, ontake() {}, oncancel() {}, onlines() {} };
const seed = (over = {}) => render(SeedPanel, { props: { table: null, seed: { name: 'Floor Spec', answer, vetting, typed: {}, options: {}, table: '', ...over } as never, ...none } }).body;

describe('the prediction of a MIMO Mixed run', () => {
	const prediction = { drives: [], controls: [], within: true, forecast: { step_s: 0.5, worst: null, cannot_fit: null, refused: null } };
	const drawn = (more = {}) => render(MmixPrediction, { props: { prediction: { ...prediction, ...more }, names: () => '' } }).body;

	it('warns, above its tables, that the floor is likely to start outside its abort lines', () => {
		const said = 'The floor is likely to start outside its abort lines: 102Z+ (about 12 lines, the worst 7.1 dB under its reference at 40 Hz).';
		const html = drawn({ start_outside: said });
		expect(words(html)).toContain(`! Warning: ${said}`);
		expect(html.indexOf('mmix-prediction-start-outside')).toBeLessThan(html.indexOf('<table'));
		expect(drawn()).not.toContain('start-outside');
	});

	it('says of a warning that names every control that no one of them is the cause', () => {
		const each = (n: number) => `10${n}Z+ (about 9${n} lines, the worst 5${n}.0 dB under its reference at 4 Hz)`;
		const controls = [1, 2, 3, 4].map((control) => ({ control, random_rms: 1, tone_rms: 1, total_rms: 1 }));
		const said = (named: number[]) => words(drawn({ controls, start_outside: `The floor is likely to start outside its abort lines: ${named.map(each).join('; ')}. The first drive stays within 6 dB up.` }));
		expect(said([1, 2, 3, 4])).toContain('It names all 4 controls: the change caps on the first drive reach them all, not one control quieter than the rest.');
		expect(said([1, 3, 4])).not.toContain('It names all');
		expect(words(drawn({ controls: controls.slice(0, 1), start_outside: each(1) }))).not.toContain('It names all');
	});
});

describe('the seed panel', () => {
	it('says nothing has changed before it says where the draft will be seeded from, and never that it was', () => {
		const text = words(seed());
		expect(text.indexOf('Nothing has changed yet.')).toBeGreaterThan(-1);
		expect(text.indexOf('Nothing has changed yet.')).toBeLessThan(text.indexOf('Will be seeded from "Floor Spec", revision A, as issued.'));
		expect(text).not.toContain('Setup seeded from');
		expect(text).toContain('Time at full level: 60 s');
	});

	it('shows what changes first and in short, with every point and what stays folded', () => {
		const html = seed();
		const text = words(html);
		expect(text).toContain('396 points, from 1 Hz, 0.01 g\u00b2/Hz to 396 Hz, 0.01 g\u00b2/Hz');
		expect(html.indexOf('What changes in the draft')).toBeLessThan(html.indexOf('What stays as the draft has it (2 settings)'));
		expect(html.split('<details').length - 1).toBe(3);
		expect(html, 'nothing long opens by itself').not.toMatch(/<details[^>]* open/);
		expect(text).toContain('2 (matched by its name)');
	});

	it('offers no apply for a seed that cannot be matched, and says why', () => {
		const stopped = { ...answer, stopped: [{ control: '2Z+', why: 'Inputs 2 and 5 both measure 2Z+.', how: 'Give one of them another name.' }] };
		const html = render(SeedPanel, { props: { seed: null, table: { name: 'Floor Spec', answer: stopped, table: { summary: '', unmatched: [], rows: [] }, changes: [], noLimits: [], options: {}, from: '' } as never, ...none } }).body;
		expect(html).not.toContain('setup-seed-table-apply');
		expect(words(html)).toContain('cannot fill this setup yet');
		expect(words(html)).toContain('Close');
		// the same advice for each of several controls is given once
		const four = { ...answer, stopped: [1, 2, 3, 4].map((n) => ({ control: `10${n}Z+`, why: `no input is at 10${n}Z+`, how: `Choose the input for channel ${n + 2}, and call it 10${n}Z+` })) };
		const many = words(render(SeedPanel, { props: { seed: null, table: { name: 'Floor Spec', answer: four, table: { summary: '', unmatched: [], rows: [] }, changes: [], noLimits: [], options: {}, from: '' } as never, ...none } }).body);
		expect(many.split('hoose the input').length - 1).toBe(1);
		expect(many).toContain('104Z+: no input is at 104Z+.');
	});

	it('keeps its buttons on the edge of what scrolls round it: it has no scroll of its own', () => {
		for (const file of ['setupFiles/SeedPanel.svelte', 'setupFiles/SetupFileBar.svelte']) {
			const style = read(file).split('<style>')[1];
			expect(rule(style, '.actions'), file).toMatch(/position: sticky;[\s\S]*bottom: calc\(-1 \* var\(--foot/);
			for (const own of ['.msg', '.pending', '.msg.pending']) expect(rule(style, own), `${file} ${own}`).not.toMatch(/overflow(-y)?: |max-height/);
		}
	});

	it('never stands its buttons over a protective number box: they come after the boxes and stay there', () => {
		const given = { ...answer, protective: [{ path: 'limits.abort', words: 'Abort above', value: 6 }] };
		const html = seed({ answer: given });
		const bar = html.indexOf('data-testid="setup-seed-to-typed"');
		const box = html.indexOf('data-testid="setup-seed-typed"');
		const take = html.indexOf('data-testid="setup-seed-take"');
		// what sticks to the foot of the view stands before the boxes, so it is never drawn over one
		expect(bar).toBeGreaterThan(-1);
		expect(bar).toBeLessThan(box);
		expect(take).toBeGreaterThan(box);
		expect(html.slice(box, take), 'nothing long between a box and the button that waits for it').not.toContain('<details');
		expect(html.slice(0, take).split('class="actions').pop()).toMatch(/^ still/);
		expect(rule(read('setupFiles/SeedPanel.svelte').split('<style>')[1], '.actions.still')).toContain('position: static');
		// with nothing to type the buttons stay in view
		expect(seed()).not.toMatch(/setup-seed-to-typed|class="actions still/);
	});

	it('has the width of the section on every test, over it and never in the summary beside it', () => {
		const screens = ['mimo/MimoRandom', 'mimomixed/MimoMixed', 'mimoshock/MimoShock', 'mimosine/MimoSine', 'mimotwr/MimoTwr', 'twr/Twr', 'explorer/Explorer', 'playback/Playback', 'recorder/Recorder', 'modal_test/ModalTest', 'modelfinder/ModelFinder', 'mixed/Mixed', 'sine/Sine', 'shock/Shock', 'srs/Srs'];
		// the Model Finder's word on where it may not run stands over the bar, above every section too
		for (const each of screens) expect(read(`${each}Screen.svelte`), each).toMatch(/\{#snippet files\(\)\}\s*(?:<!--[^>]*-->\s*<div class="side">\s*<FinderHere [\s\S]*?\/>\s*)?<SetupFileBar [^>]*\/>\s*(?:<\/div>\s*)?\{\/snippet\}[\s\S]*\n\t\{files\}\n/);
		const screen = read('RandomScreen.svelte');
		expect(screen.indexOf('<SetupFileBar')).toBeGreaterThan(-1);
		expect(screen.indexOf('<SetupFileBar')).toBeLessThan(screen.indexOf('<div class="stack">'));
		for (const file of ['RandomScreen.svelte', 'pulse/PulseScreen.svelte']) expect(read(file).split('<SummaryPane')[1].split('</SummaryPane>')[0], file).not.toMatch(/SetupFileBar|files/);
	});

	it('gives a number box the room its number takes, so no digit is cut', () => {
		const box = (value: number) => render(NumberField, { props: { id: 'n', label: 'Peak', value, unit: 'g pk', compact: true } }).body;
		expect(box(3.00021)).toContain('--chars: 7');
		expect(box(174.979)).toContain('--chars: 7');
		expect(box(0)).toContain('--chars: 1');
		expect(read('NumberField.svelte').split('<style>')[1]).toMatch(/min-width: calc\(var\(--chars, 0\) \* 1ch \+ 24px \+ var\(--unit-w/);
		for (const table of ['mimomixed/MmixPartsTable.svelte', 'mixed/MixedPartsTable.svelte']) expect(read(table).split('<style>')[1], table).not.toMatch(/nf\.compact[^}]*\{\s*width: [\d.]+em/);
	});

	it('goes past the padding at the foot of each screen that scrolls, so no line shows under the buttons', () => {
		for (const file of ['RandomScreen.svelte', 'pulse/PulseScreen.svelte']) expect(rule(read(file).split('<style>')[1], '.body'), file).toMatch(/padding: [^;]* var\(--sp-6\);[\s\S]*--foot: var\(--sp-6\);/);
	});

	it('leaves the column beside a setup as tall as what is in view', () => {
		// a pane beside the section, each with a scroll of its own, in what the header and the footer leave
		for (const file of ['RandomScreen.svelte', 'pulse/PulseScreen.svelte']) {
			const style = read(file).split('<style>')[1];
			expect(rule(style, '.beside'), file).toMatch(/display: flex;[\s\S]*min-height: 0;/);
			expect(rule(style, '.body'), file).toContain('overflow-y: auto;');
			expect(style, file).not.toMatch(/100vh/);
		}
	});
});

describe('the review of a restored table beside Arm', () => {
	const last = Array.from({ length: 9 }, (_, i) => ({ ...newRow(i + 1, 'control'), description: `Point ${i + 1}` }));
	const now = [...last, { ...newRow(10, 'control'), description: 'Tip' }];
	const acq = { restored: { source: 'project', name: 'Floor Spec', at_unix: 1, at: '' }, tableIsSeeds: true, server: { revision: 3, channels: now }, lastApplied: last, connected: true, isController: true, locked: false, busy: null } as never;

	it('names the specification a seed sent it for', () => {
		expect(words(render(RestoredTable, { props: { acq, compact: true } }).body)).toContain('From the specification "Floor Spec"');
	});

	it('has no list that scrolls with nothing to show it does', () => {
		expect(rule(read('RestoredTable.svelte').split('<style>')[1], '.review-list')).not.toMatch(/max-height|overflow/);
	});
});

describe('what holds the Start of a MIMO TWR run', () => {
	it('is a list under how many there are, and nothing where nothing holds it', () => {
		const page = (waits: string[]) => render(MtwrStartWaits, { props: { waits } }).body;
		expect(page([])).not.toContain('mtwr-start-waits');
		expect(words(page(['Enable that many rows.', 'Take another reference.']))).toContain('2 Things Hold Start Enable that many rows. Take another reference.');
		expect(page(['a', 'b']).match(/<li/g)).toHaveLength(2);
		expect(words(page(['Enable that many rows.']))).toContain('1 Thing Holds Start');
	});

	it('is listed beside the setup and on the Run card', () => {
		expect(read('mimotwr/MtwrSummary.svelte')).toContain('<MtwrStartWaits waits={mt.startNeeds} />');
		expect(read('mimotwr/MtwrRunView.svelte')).toContain('<MtwrStartWaits waits={mt.startWaits} />');
	});
});

describe("MIMO Random's drives, each against its ceiling", () => {
	it('gives the drives predicted only while the setup they were predicted for stands', () => {
		const feasibility = [{ channel: 5, ceiling_vrms: 5, predicted_vrms: null, verdict: 'not_evaluated', message: 'After system identification.' }];
		const page = (setupStatus: string) => words(render(MimoFeasibility, { props: { mimo: { check: { feasibility }, checkedKey: 'a', key: 'a', setupStatus, status: { prediction: { drive_rms_v: [1.47] } }, channels: { drives: [{ index: 5, description: 'Shaker 1' }] } } as never } }).body);
		expect(page('applied')).toContain('1.47 V rms');
		expect(page('changed')).toContain('Shaker 1');
		expect(page('changed')).not.toContain('1.47 V rms');
	});
});

describe('the preview of a MIMO reference the setup holds', () => {
	it('draws what the dry run says the setup would run, and marks it while the setup is checked again', () => {
		const view = { view: 'spectrum', title: 'Coherence, Front and Rear', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'Coherence', unit: null, scale: 'linear' }, series: [{ name: 'Reference', role: 'reference', x: [20, 2000], y: [0.3, 0.3] }] };
		const mimo = { setup: { reference: { method: 'field', previewPair: [0, 1] } }, ref: null, refKey: '', refInputKey: '', refBusy: false, connected: true, openedReference: {}, check: null, checkedKey: 'a', key: 'a', heldViews: [view], labels: ['Front', 'Rear'] };
		const page = (over = {}) => render(MimoReferencePreview, { props: { mimo: { ...mimo, ...over } as never } }).body;
		expect(page()).toContain('data-state="held"');
		expect(page()).toContain('data-testid="preview-view-0"');
		expect(page()).not.toContain('data-testid="preview-pair"');
		expect(words(page())).toContain("As the setup holds it, on the run's lines");
		expect(words(page({ key: 'b' }))).toContain('Updating to the latest edits.');
	});

	it('never shows the one last built here in its place, as if it were being updated to it', () => {
		const mimo = { setup: { reference: { method: 'field', previewPair: [0, 1] } }, ref: { ok: true, views: [], psd: null, labels: ['a', 'b'], reference: null, errors: [], warnings: [] }, refKey: 'x', refInputKey: '', refBusy: false, connected: true, openedReference: {}, check: null, labels: ['a', 'b'] };
		const html = render(MimoReferencePreview, { props: { mimo: mimo as never } }).body;
		expect(html).toContain('data-state="none"');
		expect(words(html)).toContain('The control service checks it with the setup');
	});
});

describe('the run verbs', () => {
	const run = { state: 'configured', phase: 'idle' };
	const actions = runActions({ connected: true, role: 'controller', run: run as never, setup: 'applied', setupErrors: 0, busy: null, pending: null, tableRestored: true });
	const acq = { run, actions, primary: 'start', busy: null } as never;
	const html = (over = {}) => render(RunVerbs, { props: { acq: { ...(acq as object), ...over } as never, onoverride() {}, abortKeys: 'Cmd .' } }).body;

	it('say why Start waits with no pointer on it', () => {
		expect(words(html())).toContain('Review and apply the channel table first');
	});

	it('keep the line under them where it is when it has nothing to say', () => {
		const free = runActions({ connected: true, role: 'controller', run: run as never, setup: 'applied', setupErrors: 0, busy: null, pending: null });
		expect(html({ actions: free })).toContain('data-testid="run-hint"');
		expect(rule(read('RunVerbs.svelte').split('<style>')[1], '.hint')).toContain('min-height');
	});

	it('write the shortcut of Abort in the ink of the button it is on', () => {
		expect(rule(read('RunVerbs.svelte').split('<style>')[1], '.abort kbd')).toContain('color: inherit');
	});
});

describe('a time history the service sends as an envelope', () => {
	it('is drawn on both sides in every setup and record plot, and a spectrum as one line', () => {
		const view = (unit: string) => ({ view: 'spectrum', title: 'Reference', x: { label: 'x', unit, scale: 'linear' }, y: { label: 'y', unit: 'g', scale: 'linear' }, series: [] }) as never;
		expect([view('s'), view('ms'), view('Hz')].map(bothSides)).toEqual([true, true, false]);
		for (const file of ['twr/TwrReference', 'twr/TwrPlayTable', 'shock/ShockPulseEditor', 'srs/SrsSynthesis', 'mimoshock/MsTargets', 'mimomixed/MmixReference']) {
			for (const drawn of read(`${file}.svelte`).match(/<ViewRenderer view=\{v\}[^>]*>/g) ?? ['none']) expect(drawn, file).toContain('lowLine={bothSides(v)}');
		}
	});
});

describe('where a setup came from', () => {
	it('is said once on MIMO Random\'s Setup step, and on coming back to it, and beside the verbs on its other steps', () => {
		vi.stubGlobal('localStorage', { getItem: () => null, setItem() {} });
		const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
		const said = () => [...render(MimoRandomScreen, { props: { app } }).body.matchAll(/data-testid="(setup-origin|arm-origin)"/g)].map((m) => m[1]);
		expect(said()).toEqual(['setup-origin']);
		// the bar has made the origin by now, so the verbs over it know it too
		expect(said()).toEqual(['setup-origin']);
		app.mimo.step = 'run';
		expect(said()).toEqual(['arm-origin']);
		vi.unstubAllGlobals();
	});
});
