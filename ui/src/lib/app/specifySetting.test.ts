import { describe, expect, it } from 'vitest';
import { keepSpecifyShown, SPECIFY_KEY, specifyShown } from './specifySetting';

function storage(held: Record<string, string> = {}) {
	return { held, getItem: (key: string) => held[key] ?? null, setItem: (key: string, value: string) => void (held[key] = value) };
}



describe('the setting that shows Specify', () => {
	it('is off until it is turned on, and kept', () => {
		const kept = storage();
		expect(specifyShown(kept)).toBe(false);
		keepSpecifyShown(true, kept);
		expect(kept.held[SPECIFY_KEY]).toBe('true');
		expect(specifyShown(kept)).toBe(true);
		keepSpecifyShown(false, kept);
		expect(specifyShown(kept)).toBe(false);
	});

	it('is off with no storage, or one that refuses', () => {
		const refuses = { getItem: () => { throw new Error('refused'); }, setItem: () => { throw new Error('refused'); } };
		expect(specifyShown(null)).toBe(false);
		expect(specifyShown(refuses)).toBe(false);
		expect(() => keepSpecifyShown(true, refuses)).not.toThrow();
	});
});
