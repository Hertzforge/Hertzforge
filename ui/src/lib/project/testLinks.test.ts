import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { heldFor, STILL_READING } from './testLinks';

describe('the button of a test a specification is for', () => {
	it('is held until every test has been asked, or the asking was stopped', () => {
		expect(heldFor(false, false, null)).toBe(STILL_READING);
		expect(heldFor(true, false, null)).toBeNull();
		expect(heldFor(false, true, null)).toBeNull();
	});
	it('then says why its screen cannot be opened', () => {
		expect(heldFor(true, false, 'A run is in progress.')).toBe('A run is in progress.');
	});
});

describe('the tests a specification is for', () => {
	it('are listed once every one has answered, and not a part of them before', () => {
		const source = readFileSync(new URL('./TestLinks.svelte', import.meta.url), 'utf8');
		expect(source).toContain('{#each now?.done ? fits : [] as p (p.module)}');
	});
});
