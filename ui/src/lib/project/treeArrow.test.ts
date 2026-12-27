import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

// A row whose name is cut short squeezes whatever in it may shrink. The open/close arrow is a fixed
// 14 px box; allowed to shrink, it narrows on that row alone and moves the row's icon left of every
// other row's. The layout itself needs a browser, so the rule that prevents it is held here.
const files = ['project/ProjectTree.svelte', 'workspaces/ActionTable.svelte'];

describe("a tree row's open/close arrow", () => {
	it.each(files)('never shrinks in %s', (file) => {
		const source = readFileSync(resolve(__dirname, '..', file), 'utf-8');
		const rule = source.match(/\n\t\.twist \{([^}]*)\}/);
		expect(rule, `${file} has a .twist rule`).not.toBeNull();
		expect(rule![1]).toMatch(/\n\t\tflex: none;/);
	});
});

// A name written in the color of trouble says nothing to who cannot tell the color, nor why.
describe('an object with something to check', () => {
	it('says so in words beside its name, with what it is on the pointer', () => {
		const source = readFileSync(resolve(__dirname, '..', 'project/ProjectTree.svelte'), 'utf-8');
		expect(source).toMatch(/\{#if o\.issue\}<span class="mark tag"[^>]*title=\{o\.issue\.message\}>to check<\/span>/);
	});
});
