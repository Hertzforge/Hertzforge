import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { TEST_TYPES } from '$lib/acquire/testTypes.svelte';
import { testOfScreen } from './templates';

const schema = JSON.parse(readFileSync(new URL('../../../../schema/protocol.schema.json', import.meta.url), 'utf8'));

describe('the test a report template is chosen by', () => {
	it('names every test screen as the service names its test', () => {
		const tests: string[] = schema.$defs.testSetupModule.enum;
		// A series is of many tests, and is none itself.
		const single = TEST_TYPES.filter((t) => t.id !== 'series');
		expect(testOfScreen('series')).toBeNull();
		const named = single.map((t) => testOfScreen(t.id));
		expect(named.filter((t) => t === null || !tests.includes(t))).toEqual([]);
		expect(testOfScreen('shock')).toBe('classical_shock');
		expect(new Set(named).size).toBe(single.length);
	});

	it('names no test off a test screen', () => {
		expect(testOfScreen('chooser')).toBeNull();
		expect(testOfScreen('configure')).toBeNull();
		expect(testOfScreen('calibrate')).toBeNull();
		expect(testOfScreen(null)).toBeNull();
	});

	it('asks with params the schema accepts', () => {
		const params = schema.$defs.reportTemplatesParams;
		expect(Object.keys(params.properties).sort()).toEqual(['module', 'test']);
		expect(params.additionalProperties).toBe(false);
	});
});
