// @vitest-environment node
/**
 * What is hidden for sighted users (a switch's checkbox, a label for a screen reader) is placed
 * absolutely. A switch and a scrolling setup panel each hold what is hidden in them; when they did
 * not, it was placed against the page, and the page scrolled past its end. Seen in the browser by
 * `tools/e2e-sim/switches_sim.mjs`.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const at = (path: string) => readFileSync(fileURLToPath(new URL(path, import.meta.url)), 'utf-8');
/** The declarations of a rule, by its whole selector. */
const rule = (css: string, selector: string) => new RegExp(`(?:^|\\n)\\s*${selector.replace('.', '\\.')} \\{([^}]*)\\}`).exec(css)?.[1] ?? '';

describe('what is hidden stays with what holds it', () => {
	it('the shared switch holds its checkbox', () => {
		const css = at('../theme/base.css');
		expect(rule(css, '.aq-switch input')).toContain('position: absolute');
		expect(rule(css, '.aq-switch')).toContain('position: relative');
	});

	it.each(['./RandomScreen.svelte', './pulse/PulseScreen.svelte', './series/SeriesScreen.svelte', './ConfigureScreen.svelte'])('the scrolling panel of %s holds what is in it', (file) => {
		const body = rule(at(file), '.body');
		expect(body).toContain('overflow-y: auto');
		expect(body).toContain('position: relative');
	});
});

describe('notices', () => {
	it.each(['./RandomScreen.svelte', './pulse/PulseScreen.svelte'])('take a row of their own in %s, never over a run\'s verbs and boxes', (file) => {
		const row = rule(at(file), '.notices');
		expect(row).toContain('flex: none');
		expect(row).not.toMatch(/height: 0|position: (absolute|relative|fixed)|z-index/);
		expect(at(file)).toMatch(/<div class="notices"><Notices /);
	});
});
