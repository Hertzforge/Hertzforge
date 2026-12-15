import { describe, expect, it } from 'vitest';
import type { MimoStatus } from '$lib/protocol/mimo';
import { mimoLevelStatus } from './words';

describe('the MIMO level card words', () => {
	it('says an applied setup is ready to start, not that it is not applied', () => {
		const s = (state: string) => ({ state, phase: 'idle' }) as unknown as MimoStatus;
		expect(mimoLevelStatus(s('unconfigured')).text).toBe('Setup not applied');
		expect(mimoLevelStatus(s('configured')).text).toBe('Setup applied, ready to start');
	});
});
