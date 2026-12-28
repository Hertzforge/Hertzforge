import { readFileSync } from 'node:fs';
import { expect, test } from 'vitest';

// No layout here to measure, so the rule itself is read: a short window gives up the Keys card for
// the points because each key also stands on its button, so the rule must not take those too.
test('a short window hides the Keys card and leaves each key on its button', () => {
	const css = readFileSync('src/lib/acquire/modal_test/ModalMeasure.svelte', 'utf8');
	const short = /@media \(max-height: 820px\) \{\s*([^{]+?) \{\s*display: none;/.exec(css)?.[1];
	expect(short).toBe('.panel.keys');
	expect(css).toMatch(/<section class="panel keys"/);
	expect(css).toMatch(/<span class="keys">/);
});
