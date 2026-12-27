import { readFileSync } from 'node:fs';
import { render } from 'svelte/server';
import { expect, it, vi } from 'vitest';
import { AppState } from '$lib/app/state.svelte';
import { readConfig } from '$lib/app/config';
import TopBar from './TopBar.svelte';

/** A series stopped for a person leaves the station free, and another test may run beside it. The
 * pill looked live then and did nothing: the running test holds the screen. */
it('the pill of a stopped series is off while another test runs, and says what it waits for', () => {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
	vi.spyOn(app.series, 'underWay', 'get').mockReturnValue(true);
	vi.spyOn(app.series, 'state', 'get').mockReturnValue('stopped');
	const live = vi.spyOn(app.tests, 'live', 'get').mockReturnValue(null);
	const pill = () => /<button[^>]*data-testid="series-pill-go"[^>]*>/.exec(render(TopBar, { props: { app } }).body)?.[0] ?? '';
	expect(pill()).toContain('title="Return to the Series board"');
	expect(pill()).not.toContain('disabled');
	live.mockReturnValue('model_finder');
	expect(pill()).toContain('disabled');
	expect(pill()).toContain('title="Opens when the Model Finder run ends."');
});

/** Beside a run's pill the unit picker left the bar of a narrow window (W2-30). */
it('no window width takes the unit picker off the bar', () => {
	const css = /<style>([^]*)<\/style>/.exec(readFileSync('src/lib/shell/TopBar.svelte', 'utf8'))![1].replace(/\/\*[^]*?\*\//g, '');
	const hidden = [...css.matchAll(/([^{}]+)\{[^{}]*display:\s*none/g)].map((m) => m[1]);
	expect(hidden.length).toBeGreaterThan(3);
	expect(hidden.filter((selectors) => /\.units\b/.test(selectors))).toEqual([]);
});
