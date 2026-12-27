/**
 * What every setup's summary says once it is ready. A setup with warnings can run, so the sentence
 * names the warnings left to read and never says that the setup is clean.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import { describe, expect, it } from 'vitest';

const HERE = dirname(fileURLToPath(import.meta.url));
/** It names the warnings left to read in a sentence of its own, and says clean only with none. */
const APART = ['FinderSummary.svelte'];
const SUMMARIES = readdirSync(HERE, { recursive: true, encoding: 'utf8' })
	.filter((f) => f.endsWith('Summary.svelte') && !APART.some((a) => f.endsWith(a)))
	.map((file) => ({ file, text: readFileSync(join(HERE, file), 'utf8').replace(/<!--[\s\S]*?-->|\/\*[\s\S]*?\*\//g, '') }));

describe("a setup summary's ready sentence", () => {
	it('is looked for in every summary', () => {
		expect(SUMMARIES.length).toBeGreaterThan(12);
	});

	it.each(SUMMARIES)('counts the warnings left to read: $file', ({ text }) => {
		expect(text).not.toMatch(/checks clean|nothing (is )?missing/i);
		if (text.includes('data-ready')) expect(text).toMatch(/nothingMissing\(.*warnings|\bwarnings\b.* to read/);
	});
});
