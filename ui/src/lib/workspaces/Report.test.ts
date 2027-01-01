import { render } from 'svelte/server';
import { describe, expect, it, vi } from 'vitest';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import type { ProjectSummary, ReportEditor } from '$lib/protocol/types';
import Report from './Report.svelte';

async function opened(editor: Partial<ReportEditor> = {}, answers: Record<string, unknown> = {}) {
	const app = new AppState(readConfig(''));
	app.analysis.request = vi.fn(async (method: string) => (method === 'report.editor' ? { selected: null, title: 'R', marking: '', marking_color: 'ink', blocks: 1, insert: [], block: null, ...editor } : method === 'report.views' ? null : (answers[method] ?? {}))) as never;
	app.project.summary = { title: 't', file: null, modified: false, active_geometry: null, links: [], objects: [{ name: 'R', kind: 'report', groups: [] }] } as unknown as ProjectSummary;
	await app.report.show('R');
	const html = () => render(Report as never, { props: { app } as never, context: new Map([['app', app]]) }).body.replace(/<!--.*?-->/g, '');
	return { app, html };
}
const text = (html: string) => html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
const part = (html: string, testid: string) => html.split(`data-testid="${testid}"`)[1] ?? '';

describe('what a report can be done with', () => {
	it('offers Issue on a report of nothing issued, and says nothing of who issued it', async () => {
		const can = (await opened()).html();
		expect(can).toContain('data-testid="report-issue"');
		expect(part(can, 'report-issue').split('>')[0]).not.toContain('aria-disabled="true"');
		expect(can).not.toContain('report-specification-issued');
	});
	it('does not offer Issue on one that cannot be issued, and says where to turn that on', async () => {
		const cannot = (await opened({ no_issue: 'Identity and issue is off. Turn it on with Report Features.' })).html();
		expect(part(cannot, 'report-issue').split('>')[0]).toContain('aria-disabled="true"');
		expect(text(part(cannot, 'report-no-issue').split('</p>')[0])).toContain('It cannot be issued yet. Identity and issue is off. Turn it on with Report Features.');
	});
	it('says who issued the specification it is of and when, and still offers to issue the report', async () => {
		const issued = [{ specification: 'Ascent Level', revision: 'B', by: 'A. Person', when: '2026-12-24 10:24 UTC' }];
		const said = 'Ascent Level, revision B, was issued by A. Person on 2026-12-24 10:24 UTC.';
		const html = (await opened({ issued })).html();
		expect(text(part(html, 'report-specification-issued').split('</p>')[0])).toContain(said);
		expect(html).toContain('data-testid="report-issue"');
		expect(part(html, 'report-issue').split('>')[0]).not.toContain('aria-disabled="true"');
		expect(html).not.toContain('It cannot be issued yet');
		// and where the report cannot be, both are said
		const cannot = (await opened({ issued, no_issue: 'Identity and issue is off.' })).html();
		expect(text(part(cannot, 'report-specification-issued').split('</p>')[0])).toContain(said);
		expect(text(part(cannot, 'report-no-issue').split('</p>')[0])).toContain('Identity and issue is off.');
	});
	it('says the reason as a sentence, and offers Issue where the service gives none', async () => {
		const at = 'It has no identity to be issued under: turn on Identity and issue with Report Features in the Report workspace';
		expect(text(part((await opened({ no_issue: at })).html(), 'report-no-issue').split('</p>')[0])).toMatch(/Report workspace\.$/);
		const can = (await opened({ no_issue: null })).html();
		expect(can).not.toContain('report-no-issue');
		expect(part(can, 'report-issue').split('>')[0]).not.toContain('aria-disabled="true"');
	});
	it('says by the Print button what the note of the print says', async () => {
		const { app, html } = await opened({}, { 'report.print': { html: '<p>page</p>', owed: [], index: [], note: 'Printing writes no table file of its points: Save as Web Page does.' } });
		expect(html()).not.toContain('report-print-note');
		await app.report.print();
		expect(text(part(html(), 'report-print-note').split('</p>')[0])).toContain('Printing writes no table file of its points: Save as Web Page does.');
	});
});

describe('a report that is not made', () => {
	it('says why by the button and in place of the report shown before, which one press brings back', async () => {
		const { app, html } = await opened();
		app.report.page = { name: 'R', title: 'The run before', marking: '', css: '', blocks: [], references: [] } as never;
		expect(html()).toContain('The run before');
		const asked = app.analysis.request;
		app.analysis.request = vi.fn(async (method: string, params?: unknown) => {
			if (method === 'report.generate') throw new Error('the project holds runs of MIMO Random, MIMO Sine; choose the run the report is of');
			return asked(method as never, params as never);
		}) as never;
		await app.report.generate('run');
		const said = 'No report was made. The project holds runs of MIMO Random, MIMO Sine; choose the run the report is of.';
		expect(text(part(html(), 'report-refused').split('</p>')[0])).toContain(said);
		expect(text(part(html(), 'report-none-made'))).toContain(said);
		expect(html()).not.toContain('The run before');
		expect(part(html(), 'report-none-made')).toContain('Show R');
		await app.report.show('R');
		expect(html()).not.toContain('report-none-made');
	});
	it('sends the run chosen', async () => {
		const { app } = await opened({}, { 'report.generate': { name: 'R', project: { objects: [] } } });
		await app.report.generate('run', undefined, 'Run Record (2)');
		expect(app.analysis.request).toHaveBeenCalledWith('report.generate', { template: 'run', run: 'Run Record (2)' });
	});
});

describe('another run chosen to report', () => {
	it('takes the report of the run before off at once, with all that would act on it', async () => {
		const { app, html } = await opened({}, { 'report.generate': { name: 'R', project: { objects: [] } } });
		app.report.page = { name: 'R', title: 'The run before', marking: '', css: '', blocks: [], references: [] } as never;
		expect(html()).toContain('The run before');
		app.report.leave('MIMO Sine, Four Point Dwell');
		expect(html()).not.toContain('The run before');
		expect(text(part(html(), 'report-awaited'))).toContain('No report of MIMO Sine, Four Point Dwell is shown. Press Generate Report to make one.');
		expect(part(html(), 'report-awaited')).toContain('Show R');
		for (const act of ['report-save', 'report-print', 'report-issue', 'report-bar', 'report-pane']) expect(html()).not.toContain(`data-testid="${act}"`);
		await app.report.show('R');
		expect(html()).not.toContain('report-awaited');
		app.report.leave('MIMO Sine, Four Point Dwell');
		await app.report.generate('run', undefined, 'Run Record (2)');
		expect(html()).not.toContain('report-awaited');
	});
});
