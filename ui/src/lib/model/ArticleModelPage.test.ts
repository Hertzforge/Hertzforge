/**
 * The article model page, rendered on the server build from the golden answers: the markup is
 * what is checked, not the plots' drawing.
 */
import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import { VERDICT_WORDS } from '$lib/acquire/model/model';
import type { ArticleModelCheck, ArticleModelTimeline } from '$lib/protocol/articleModel';
import ArticleModelPage from './ArticleModelPage.svelte';
import { goldenAnswer, overlay } from './articleModelFixtures';
import { ArticleModelStore } from './articleModelStore.svelte';
import { DAMPING_AS_READ } from './modelWords';

async function page(over: Record<string, unknown> = {}, act: (s: ArticleModelStore) => void = () => {}) {
	const store = new ArticleModelStore({
		request: async <R>(method: string) => {
			const what = method.replace('article_model.', '');
			return (over[what] ?? (what === 'levels' ? overlay() : goldenAnswer(what))) as R;
		}
	});
	await store.open('Bracket');
	act(store);
	const { body } = render(ArticleModelPage, { props: { store, name: 'Bracket' } });
	return { html: body, text: body.replace(/<!--.*?-->/g, '').replace(/<style.*?<\/style>/gs, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ') };
}

const timeline = goldenAnswer('timeline') as ArticleModelTimeline;

describe('the article model page', () => {
	it('says what the model is of, and offers its hash to copy', async () => {
		const { html, text } = await page();
		expect(text).toContain(goldenAnswer('read').content_hash);
		expect(html).toContain('data-testid="model-copy-hash"');
		for (const said of ['Example Bracket, EB-100, revision A', 'Example Plate', 'Four M8, 20 N m, Upright', 'Simulator', 'By Model Finder, on the simulator', '2026-12-23 04:26 UTC', 'Model Finder, golden-article-model', '24 to 176 Hz']) expect(text).toContain(said);
	});

	it('tells the levels apart by line style and label, and says which are off', async () => {
		const { html, text } = await page({}, (s) => s.toggleLevel(1));
		const swatches = [...html.matchAll(/stroke-dasharray="([^"]*)"/g)].map((m) => m[1]);
		expect(new Set(swatches.slice(0, 2)).size).toBe(2);
		expect(text).toMatch(/Level 0, -13\.7 dB\s+Shown/);
		expect(text).toMatch(/Level 1, -5\.7 dB\s+Hidden/);
		expect(text).toContain('Level 1: 20 of 20 lines take a direction from another level.');
	});

	it('gives each resonance at each level with its change', async () => {
		const { html, text } = await page();
		expect(html).toContain('data-testid="model-tracks"');
		expect(text).toContain('-2.00 Hz (-2.08%)');
		expect(text).toContain('8.50');
		expect(text).not.toContain('+0.50');
		expect(text).toContain(DAMPING_AS_READ);
	});

	it('says so plainly when the model has no resonance table, and draws no empty plot', async () => {
		const { html, text } = await page({
			read: { ...goldenAnswer('read'), provenance: { ...goldenAnswer('read').provenance, made_by: 'stored_from_test' } },
			resonances: { made: false, levels: [{ level: 0, reached_db: -3, state: 'not_made' }], tracks: [] }
		});
		expect(text).toContain('This model has no resonance table. A model stored from a test');
		expect(html).not.toContain('model-tracks');
		expect(html).not.toContain('data-testid="model-resonances"');
	});

	it('names a level a resonance was not found at, in place of a value', async () => {
		const r = goldenAnswer('resonances');
		const { html, text } = await page({ resonances: { ...r, tracks: [{ ...r.tracks[0], points: r.tracks[0].points.slice(0, 1), missing: [1], whole: null }] } });
		expect(html.match(/model-mode-missing/g)).toHaveLength(1);
		// the words under the table are the ones the end of the run gives
		expect(text).toContain('Not found: resonance 1 at level 1. There it moved too far to follow, flattened out or left the band.');
		expect((await page()).html).not.toContain('model-not-found');
		expect(text).toMatch(/1\s+-5\.7 dB\s+Not found at this level/);
	});

	it('says that the response jumped in the climb, what that means and who let the run go on', async () => {
		const climb = { ended: 'completed', ended_words: 'Every level it could reach was measured.', abrupt: [{ asked_db: -8.5, level: 1, reasons: ['The resonance at 84.17 Hz is gone.'] }], abrupt_words: 'Do not rely on the model here.', left_out: [], notes: ['Continued after a hold: go on (by A. Operator)'], closing: null, again: [] };
		const jumped = await page({ read: { ...goldenAnswer('read'), climb } });
		expect(jumped.html).toMatch(/data-testid="model-climb" data-abrupt="1"/);
		for (const said of ['The Response Jumped at One Level', 'Do not rely on the model here.', 'Level 1, asked -8.5 dB, reached -5.7 dB: The resonance at 84.17 Hz is gone.', 'by A. Operator']) expect(jumped.text).toContain(said);
		expect((await page({ read: { ...goldenAnswer('read'), climb: { ...climb, abrupt: [], abrupt_words: null } } })).text).not.toContain('Jumped');
		expect((await page()).html).not.toContain('model-climb');
	});

	it('says who typed the ceiling, the highest level played and what the levels do not certify', async () => {
		const climb = { ended: 'completed', ended_words: 'Every level it could reach was measured.', abrupt: [], abrupt_words: null, left_out: [], notes: [], closing: null, again: [], typed_words: 'Ceiling typed by A. Person: 50% of the highest test. Highest level played: 50%.', means: 'It does not certify any level as safe for another signal.' };
		const { text } = await page({ read: { ...goldenAnswer('read'), climb } });
		expect(text).toContain(climb.typed_words);
		expect(text).toContain(climb.means);
		expect((await page({ read: { ...goldenAnswer('read'), climb: { ...climb, typed_words: null } } })).html).not.toContain('model-typed-ceiling');
	});

	it('says what the end of the run broke off is not finished and left out, in words and in the time driven', async () => {
		const climb = { ended: 'stopped', ended_words: 'It ended early.', abrupt: [], abrupt_words: null, left_out: ['Not finished, left out: the burst 6.0 dB under the ceiling. It was stopped by A. Operator after 3.2 s of drive.'], notes: [], closing: null, again: [] };
		const exposure = goldenAnswer('exposure');
		const { html, text } = await page({ read: { ...goldenAnswer('read'), climb }, exposure: { ...exposure, rows: [...exposure.rows, { what: 'burst', level: null, asked_db: -8.5, time_at_level_s: 3.2, lower_bound: false, left_out: true }] } });
		expect(html).toContain('data-testid="model-left-out"');
		expect(text).toMatch(/Not Finished, Left Out .*The burst 6\.0 dB under the ceiling\. It was stopped by A\. Operator after 3\.2 s of drive\./);
		expect(text).toMatch(/not finished, left out\s+-8\.5 dB/);
		expect((await page({ read: { ...goldenAnswer('read'), climb: { ...climb, left_out: [] } } })).html).not.toContain('model-left-out');
	});

	it('keeps the closing reading the model was stored with beside each later survey', async () => {
		const climb = { ended: 'completed', ended_words: 'Every level it could reach was measured.', abrupt: [], abrupt_words: null, left_out: [], notes: [], closing: { state: 'different', label: 'Different at the End of the Run', mark: 'warn', message: 'It did not match.' }, again: [{ when: '2026-12-24 10:00 UTC', by: 'Shell', label: 'Came Back After 25 min', mark: 'pass', message: 'It matches the opening one.' }] };
		const { html, text } = await page({ read: { ...goldenAnswer('read'), climb } });
		expect(text).toMatch(/At the end of the run .*Different at the End of the Run .*Surveyed again 2026-12-24 10:00 UTC, by Shell .*Came Back After 25 min/);
		expect(html).toContain('data-state="different"');
		expect((await page({ read: { ...goldenAnswer('read'), climb: { ...climb, closing: null, again: [] } } })).html).not.toContain('model-closing');
	});

	it('tells every verdict by its word and a shape of its own', async () => {
		const verdicts = Object.keys(VERDICT_WORDS) as ArticleModelCheck['verdict'][];
		const checks = verdicts.map((verdict, i) => ({ ...timeline.checks[0], seq: i + 1, verdict, verdict_words: VERDICT_WORDS[verdict].word }));
		const { html, text } = await page({ timeline: { ...timeline, checks } });
		for (const v of verdicts) expect(text).toContain(VERDICT_WORDS[v].word);
		const marks = [...html.slice(html.indexOf('model-ledger')).matchAll(/data-mark="(\w+)"/g)].map((m) => m[1]);
		expect(marks).toEqual(verdicts.map((v) => VERDICT_WORDS[v].mark));
		expect(new Set(marks).size).toBe(5);
	});

	it('says a verdict in the words the run screens say it', () => {
		for (const c of timeline.checks) expect(c.verdict_words).toBe(VERDICT_WORDS[c.verdict].word);
	});

	it('lists what each check found, and the tests that used the model', async () => {
		const golden = await page();
		expect(golden.text).toContain('Resonance 1 went from 96 to 95.4 Hz (-0.62%).');
		expect(golden.text).toMatch(/Same unit and setup \(001\)\.\s+The model's verdict/);
		expect(golden.text).toContain('No test has run from this model.');
		const used = [{ seq: 3, when: '2026-12-24 04:26 UTC', run: { run_uid: 'later', test: 'mimo_random' }, source: 'SIM', person: 'A. Operator' }];
		expect((await page({ timeline: { ...timeline, used } })).text).toMatch(/MIMO Random, later\s*, let go on by A\. Operator/);
		expect((await page({ timeline: { ...timeline, verdict: null, own: null, checks: [], used: [] } })).text).toContain('This copy of the model has not been checked since it was made.');
	});

	// A series checks its own copy of the model, and this page said only that the model had not been checked.
	it('says where another copy of the model was checked', async () => {
		const copies = [{ folder: '/data/prepared/model', checks: 6, when: '2026-12-25 04:26 UTC', verdict_words: 'Drifted', setup: 'same', setup_words: 'Same unit and setup' }];
		expect((await page({ timeline: { ...timeline, verdict: null, own: null, checks: [], used: [], copies } })).text).toMatch(/Another copy of this model was checked, and its checks are kept with it: 6 checks, the last 2026-12-25 04:26 UTC, Same unit and setup, Drifted\. It is in \/data\/prepared\/model/);
		expect((await page()).text).not.toContain('Another copy');
	});

	it('shows a refused model as refused, with the reason and nothing else', async () => {
		const { html, text } = await page({}, (s) => {
			s.refused = 'model.json is not what was written';
		});
		expect(text).toContain('Refused');
		expect(text).toContain('model.json is not what was written');
		expect(text).not.toContain('Example Bracket');
		expect(text).not.toContain('sha256:');
		for (const gone of ['model-identity', 'model-plot', 'model-ledger', 'model-verdict']) expect(html).not.toContain(gone);
	});

	it('says the time driven, and that a time worked out from frames is a lower bound', async () => {
		expect((await page()).text).toMatch(/Total\s+16\.5 s/);
		const exposure = { ...goldenAnswer('exposure'), lower_bound: true, total_s: 135 };
		expect((await page({ exposure })).text).toMatch(/Total\s+at least 2 min 15 s/);
	});

	it('draws a measured direction, a carried one and an unknown one each its own way', async () => {
		const level = { level: 1, reached_db: -5.7, lines: 4, strengths: [{ measured: 2, carried: [{ level: 0, lines: 1 }], unknown: 1 }], spans: [{ low_hz: 8, high_hz: 16, sources: [1] }, { low_hz: 24, high_hz: 24, sources: [0] }, { low_hz: 32, high_hz: 32, sources: [-1] }] };
		const { html, text } = await page({ directions: { levels: [level] } });
		expect([...html.matchAll(/data-how="(\w+)"/g)].map((m) => m[1])).toEqual(['measured', 'carried', 'unknown']);
		expect(text).toContain('2 measured, 1 from level 0, 1 unknown');
		expect((await page({ directions: { levels: [{ ...level, spans: null }] } })).text).toContain('Changes too often to draw');
	});
});
