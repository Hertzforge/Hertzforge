import { render } from 'svelte/server';
import { afterEach, expect, it } from 'vitest';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import { panes } from '$lib/shell/pane/panes.svelte';
import ProjectPanel from './ProjectPanel.svelte';

const app = () => new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=none'));
const drawn = (it: AppState) => render(ProjectPanel as never, { props: { app: it } as never }).body.replace(/<!--[^]*?-->/g, '');
const strip = (html: string) => /<button class="strip[^>]*>/.exec(html)?.[0] ?? '';
afterEach(() => panes.set('project', false));

it('shows, whatever package is on show, the question an import asks and what the service said of the files brought in', () => {
	const it = app();
	it.project.importNotes = ['Flight: origin not stated'];
	it.project.question = { file: 'flight1.unv', ask: { param: 'replaces', title: 'A newer version of a file in this project', question: 'Flight came from it.', label: '', value: 1, answer: 'Import', choices: [{ value: 1, label: 'Replace Flight' }, { value: 2, label: 'Bring It In Beside' }] } };
	expect(drawn(it)).toContain('Bring It In Beside');
	expect(drawn(it)).toContain('Flight: origin not stated');
});

it('says on its folded strip what waits to be read there', () => {
	const it = app();
	panes.set('project', true);
	expect(strip(drawn(it))).toContain('aria-label="Open Project"');
	it.project.importNotes = ['Flight: origin not stated'];
	expect(strip(drawn(it))).toContain('aria-label="Open Project, 1 note on what was imported"');
	it.project.exportNote = { note: 'a.mat was written.' };
	expect(strip(drawn(it))).toContain('aria-label="Open Project, 2 notes on what was imported or exported"');
	it.project.importNotes = [];
	expect(strip(drawn(it))).toContain('aria-label="Open Project, 1 note on what was exported"');
	it.project.error = 'The file could not be read.';
	expect(strip(drawn(it))).toContain('aria-label="Open Project, something was refused"');
});

it('folds and opens by buttons that say which, and keeps what is in it drawn', () => {
	const it = app();
	it.project.error = 'The file could not be read.';
	expect(drawn(it)).toMatch(/data-testid="pane-fold-project"[^>]*aria-expanded="true"/);
	panes.set('project', true);
	expect(strip(drawn(it))).toContain('aria-expanded="false"');
	expect(drawn(it)).toContain('The file could not be read.');
	expect(drawn(it)).toMatch(/<div class="in[^>]* hidden/);
});
