import { readFileSync } from 'node:fs';
import { render } from 'svelte/server';
import { expect, it } from 'vitest';
import { readConfig } from '$lib/app/config';
import { AppState } from '$lib/app/state.svelte';
import FileBar, { refusal } from './FileBar.svelte';

it('keeps Save and Import on the page as a stop of the Tab key while it works: a button disabled as it is pressed drops the focus', () => {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=none'));
	app.project.summary = { title: 't', file: '/a.hforge', modified: true, active_geometry: null, links: [], objects: [] } as never;
	Object.defineProperty(app.analysis, 'isOpen', { value: true });
	app.project.busy = 'Saving';
	const save = /<button[^>]*data-testid="project-save"[^>]*>/.exec(render(FileBar, { props: { app } }).body)![0];
	expect(save).not.toMatch(/\sdisabled/);
	expect(save).toContain('aria-disabled="true"');
	// an import's question gives the focus back to Import while the file comes in
	const again = /<button[^>]*data-testid="project-import"[^>]*>/.exec(render(FileBar, { props: { app } }).body)![0];
	expect(again).not.toMatch(/\sdisabled/);
	expect(again).toContain('aria-disabled="true"');
});

it('says why a file was not imported with its name as it is written, and nothing of its path', () => {
	const source = readFileSync(new URL('./FileBar.svelte', import.meta.url), 'utf8');
	expect(source).not.toContain('Check the path, or choose the file.');
	expect(refusal('flight.csv: the header has no time column')).toBe('flight.csv: the header has no time column.');
	expect(refusal('no such file')).toBe('No such file.');
});
