// @vitest-environment node
/**
 * Building a series by hand: what a new plan holds, what it still asks for, the file it is saved
 * as, and what the board sends. That the control service takes such a plan and runs it is the
 * service's own test (`series_service.rs`).
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import type { SeriesModelEntry } from '$lib/protocol/series';
import { PERSON_HOLDS, fakeControl } from '$lib/agent/fixtures/seatData';
import { AcquireState } from '../store.svelte';
import SeriesBuild from './SeriesBuild.svelte';
import { readPlan, SeriesPlanDraft, setupWords } from './seriesPlan.svelte';
import { SeriesStore } from './seriesStore.svelte';

const golden = (name: string) => JSON.parse(readFileSync(fileURLToPath(new URL(`../../../../../schema/golden/series/${name}.json`, import.meta.url)), 'utf-8'));
const MODEL: SeriesModelEntry = golden('response_list').result.models[0];
const SETUP = { title: 'Life', channels: { controls: [{}, {}], drives: [{}] }, schedule: { mode: 'auto', full_level_s: 60, levels: [{ db: -6 }, { db: 0 }] } };

function kept(): Storage {
	const m = new Map<string, string>();
	return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v), removeItem: (k: string) => void m.delete(k) } as Storage;
}
/** Three tests, with everything a person must say said. */
function whole(local: Storage | null = null): SeriesPlanDraft {
	const p = new SeriesPlanDraft(local);
	for (let i = 0; i < 3; i++) p.add('Life', structuredClone(SETUP), { kind: 'typed' });
	p.choose(MODEL);
	p.draft.name = 'Bracket, Vertical';
	p.draft.by = 'A. Engineer';
	for (const t of p.draft.tests) t.revision = 'B';
	return p;
}

describe('a new plan', () => {
	it('starts every term at its cautious value and every condition at its strictest', () => {
		const p = new SeriesPlanDraft(null);
		p.add('Life', SETUP, { kind: 'typed' });
		const w = p.wire();
		expect([w.on_drifted, w.on_compared, w.policy.two_people]).toEqual(['person', 'person', 'required']);
		expect([w.policy.response_percent, w.policy.drive_percent]).toEqual([70, 80]);
		expect(w.tests[0].conditions).toEqual({ alarms: 'none', lines_percent: 100, limit_over_db: 0 });
	});

	it('fills in nothing that only a person knows', () => {
		const p = new SeriesPlanDraft(null);
		p.add('Life', SETUP, { kind: 'typed' });
		expect(p.wants).toEqual(['Name the series.', 'Choose the article model.', "Life: give its specification's revision.", 'Name who answers for the limits.']);
		expect(whole().wants).toEqual([]);
	});

	it('names the issued specification a setup was filled from', () => {
		const p = new SeriesPlanDraft(null);
		p.add('', SETUP, { kind: 'seed', object: 'Shaker Qualification', checksum: 'ab12' });
		expect(p.wire().tests[0].specification).toEqual({ name: 'Shaker Qualification', revision: '', sha256: 'ab12' });
		// The hash is of that object: its revision may be typed, and another name or revision is another specification.
		p.draft.tests[0].revision = 'C';
		expect(p.wire().tests[0].specification.sha256).toBe('ab12');
		p.copy(0);
		p.draft.tests[1].revision = 'D';
		expect(p.wire().tests[1].specification.sha256).toBeNull();
		p.draft.tests[1].revision = 'C';
		expect(p.wire().tests[1].specification.sha256).toBe('ab12');
		p.draft.tests[1].specification = 'Another';
		expect(p.wire().tests[1].specification.sha256).toBeNull();
		p.remove(1);
		p.draft.tests[0].revision = '';
	});
});

describe('the tests of a plan', () => {
	it('takes the revision a specification was issued as, and counts a copy of a copy on', () => {
		const p = new SeriesPlanDraft(null);
		p.add('', { ...SETUP, title: 'Life, revision A' }, { kind: 'seed', object: 'Life Object', checksum: 'ab12', issued: { specification: 'Life', revision: 'A' } });
		expect(p.wire().tests[0].specification).toEqual({ name: 'Life', revision: 'A', sha256: 'ab12' });
		p.copy(0);
		p.copy(1);
		expect(p.draft.tests.map((t) => t.name)).toEqual(['Life, revision A', 'Life, revision A (2)', 'Life, revision A (3)']);
	});

	it('keeps their order and gives each a name of its own', () => {
		const p = whole();
		const names = () => p.draft.tests.map((t) => t.name);
		expect(names()).toEqual(['Life', 'Life (2)', 'Life (3)']);
		p.move(2, -1);
		expect(names()).toEqual(['Life', 'Life (3)', 'Life (2)']);
		p.move(0, -1);
		p.copy(0);
		expect(names()).toEqual(['Life', 'Life (4)', 'Life (3)', 'Life (2)']);
		p.remove(1);
		expect(names()).toEqual(['Life', 'Life (3)', 'Life (2)']);
	});

	it('says what keeps a setup out of a series', () => {
		expect(setupWords(SETUP)).toEqual({ words: 'Life. 2 controls, 1 drive. 2 levels from -6 dB, 60 s at full level', problem: null });
		expect(setupWords({ ...SETUP, schedule: { ...SETUP.schedule, mode: 'manual' } }).problem).toContain('A person steps its levels');
		expect(setupWords({ ...SETUP, schedule: { ...SETUP.schedule, full_level_s: 0 } }).problem).toContain('no time at full level');
	});

	it('refuses a number that is none, or out of its range', () => {
		const p = whole();
		p.draft.tests[1].lines = '90 percent';
		p.draft.tests[2].over = '7';
		p.draft.drive = '120';
		expect(p.wants).toHaveLength(3);
		expect(p.wants[0]).toContain('Life (2)');
	});
});

describe('the plan as a file', () => {
	it('comes back as it was saved', () => {
		const p = whole();
		p.draft.on_compared = 'step';
		p.draft.tests[0].time = '95';
		const again = new SeriesPlanDraft(null);
		expect(again.read(JSON.stringify(p.wire()), 'a.json')).toBe(true);
		expect(again.wire()).toEqual(p.wire());
	});

	it('is kept for a reload', () => {
		const local = kept();
		whole(local).keep();
		expect(new SeriesPlanDraft(local).wire()).toEqual(whole().wire());
	});

	it('is refused by name when it holds what is not known, and leaves the screen as it was', () => {
		const p = whole();
		const file = { ...p.wire(), on_changed: 'step' };
		(file.tests[0].conditions as Record<string, unknown>).lines = 90;
		expect(p.read(JSON.stringify(file), 'a.json')).toBe(false);
		expect(p.note?.text).toContain('"on_changed" in the plan');
		expect(p.note?.text).toContain(`"lines" in a test's pass conditions`);
		expect(p.draft.tests).toHaveLength(3);
		expect(() => readPlan('{"format":"another/1"}', () => 1)).toThrow('not a series plan');
		expect(() => readPlan(JSON.stringify({ ...whole().wire(), on_drifted: 'go_on' }), () => 1)).toThrow('on_drifted');
	});

	it("reads the golden plan, which is the contract's own", () => {
		const plan = golden('request_build').params.plan;
		const p = new SeriesPlanDraft(null);
		expect(p.read(JSON.stringify(plan), 'golden')).toBe(true);
		// What it leaves to the service's own rule is stated.
		expect(p.wire()).toEqual({ ...plan, tests: [{ ...plan.tests[0], conditions: { ...plan.tests[0].conditions, limit_over_db: 0 } }] });
	});
});

describe('the screen', () => {
	function board(models: SeriesModelEntry[]) {
		const control = fakeControl();
		const client = Object.assign(control, { status: 'open', isOpen: true, url: 'ws://t/', detail: null });
		const acq = new AcquireState(client as never, { name: 'Bench', session: null, local: null, drafts: false });
		acq.session = PERSON_HOLDS;
		const series = new SeriesStore(acq, { local: null });
		series.list = { prepared: [], saved: [], models, data_folder: '/data' };
		const app = { series, acquire: acq, analysis: { isOpen: false }, project: { summary: null }, mimo: { wire: null }, tests: {} };
		const html = () => render(SeriesBuild, { props: { app: app as never, series } }).body.replace(/<!--[^]*?-->/g, '');
		return { control, series, html };
	}

	it('says it is ready only once the service finds nothing against a setup', async () => {
		const { html, series, control } = board([]);
		expect(html()).toContain('there is none in the service');
		expect(html()).toMatch(/plan-data-folder"[^>]*>\/data</);
		expect(html()).toMatch(/aria-disabled="true"[^>]*data-testid="plan-build"/);
		series.plan.draft = whole().draft;
		expect(html()).toContain('Reading the setups.');
		const finds = (problems: unknown[]) => (control.refuse['series.build'] = new RequestError('refused', 'No.', 'series.build', 'bad_plan' as never, { problems }));
		finds([{ step: null, reason: 'no_name', message: 'The series has no name.' }, { step: 1, reason: 'would_stop', message: 'Life (2): its reference asks for more than its drives can give.' }]);
		await series.judge();
		expect((control.sent.at(-1)!.params as { plan: { name: string } }).plan.name).toBe('');
		expect(html()).toMatch(/plan-test-1-stops[^]*Its reference asks for more/);
		expect(html()).toMatch(/aria-disabled="true"[^>]*data-testid="plan-build"/);
		expect(html()).toContain('Life (2) cannot be in a series');
		finds([{ step: null, reason: 'no_name', message: 'The series has no name.' }]);
		series.plan.remove(1);
		expect(html()).toContain('Reading the setups.');
		await series.judge();
		expect(html()).toContain('Ready to build.');
		expect(html()).toMatch(/aria-disabled="false"[^>]*data-testid="plan-build"/);
	});

	it('says when the unit on the table is not the one the model is of', () => {
		const { html, series } = board([MODEL]);
		series.plan.draft = whole().draft;
		expect(html()).not.toContain('plan-other-unit');
		series.plan.draft.unit = 'SN 9';
		expect(html()).toContain('The model is of serial SN 7');
	});

	it('builds the plan and loads what was built, and loads nothing that was refused', async () => {
		const { control, series } = board([MODEL]);
		series.plan.draft = whole().draft;
		control.answers['series.build'] = golden('response_build').result;
		control.answers['series.load'] = golden('response_load').result;
		control.answers['series.record'] = { entries: [], last: 0 };
		expect(await series.build()).toBe(true);
		const sent = control.sent.filter((s) => ['series.build', 'series.load', 'series.sign'].includes(s.method));
		expect(sent).toEqual([
			{ method: 'series.build', params: { plan: series.plan.wire() } },
			{ method: 'series.load', params: { path: 'prepared/bracket-vertical' } }
		]);
		control.refuse['series.build'] = new RequestError('refused', 'No.', 'series.build', 'bad_plan' as never);
		const loads = () => control.sent.filter((s) => s.method === 'series.load').length;
		const before = loads();
		expect(await series.build()).toBe(false);
		expect(loads()).toBe(before);
		expect(series.refusal?.title).toBe('The Series Cannot Be Built');
	});
});
