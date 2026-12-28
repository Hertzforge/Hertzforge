import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';

// No layout here to measure, so the rule itself is read: the workspace must be the containing box of
// what its panes place, and must not be a box that focus can scroll.
test('the workspace holds what its panes place, so focus never pushes the header off the window', () => {
	const css = readFileSync('src/lib/shell/Shell.svelte', 'utf8');
	const rule = /\n\t\.workspace \{([^}]*)\}/.exec(css)?.[1] ?? '';
	expect(rule).toMatch(/position: relative;/);
	expect(rule).toMatch(/overflow: clip;/);
});

test('a long path in a message breaks at the edge of its box, and a table heading is never split', () => {
	// a checkout on Windows ends its lines with CRLF
	const css = readFileSync('src/lib/theme/base.css', 'utf8').replace(/\r\n/g, '\n');
	expect(css).toMatch(/\np,\nli,\ndd \{\s*overflow-wrap: break-word;/);
	expect(/\nbody \{([^}]*)\}/.exec(css)?.[1]).not.toMatch(/overflow-wrap/);
});
