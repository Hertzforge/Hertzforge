import { readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { describe, expect, it } from 'vitest';

// read from the disk: a style sheet imported in a test comes back empty
const sources = readdirSync('src', { recursive: true, encoding: 'utf-8' })
	.filter((path) => /\.(svelte|css|ts)$/.test(path) && !path.endsWith('.test.ts'))
	.map((path): [string, string] => [path.replaceAll('\\', '/'), readFileSync(join('src', path), 'utf-8')]);

/** The names a source gives a value: declared in a style, set as a `style:` directive or by script. */
function given(text: string): string[] {
	return [...text.matchAll(/(--[a-z][\w-]*)\s*:|style:(--[\w-]+)|setProperty\(\s*['"`](--[\w-]+)/g)].map((m) => m[1] ?? m[2] ?? m[3]);
}

describe('the style names', () => {
	it('are read from the whole shell', () => {
		expect(sources.length).toBeGreaterThan(300);
	});

	it('used anywhere are defined somewhere: an undefined one draws as nothing, or as a fallback no theme changes', () => {
		const known = new Set(sources.flatMap(([, text]) => given(text)));
		const missing = sources.flatMap(([path, text]) => [...text.matchAll(/var\((--[\w-]+)/g)].filter((m) => !known.has(m[1])).map((m) => `${path}: ${m[1]}`));
		expect([...new Set(missing)]).toEqual([]);
	});

	it('give the Abort button its fill in one place', () => {
		// the chip that says a run was aborted is not a button
		const painted = sources.filter(([, text]) => /(?<!\.chip)\.abort[^{},]*\{[^}]*background: var\(--status-fail-fill\)/.test(text)).map(([path]) => path);
		expect(painted).toEqual(['lib/theme/base.css']);
	});
});
