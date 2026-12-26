import { describe, expect, it } from 'vitest';
import { afterRun, homeOf } from './focusHome';

const button = (more = {}) => ({ isConnected: true, disabled: false, ...more }) as unknown as HTMLElement;

describe('where the focus goes', () => {
	it('is the form once a run at Sources opened the next one, and the result elsewhere', () => {
		expect(afterRun({ stage: 0, open: true, preview: false })).toBe('form');
		expect(afterRun({ stage: 0, open: true, preview: true }), 'a preview is there to be read').toBe('result');
		expect(afterRun({ stage: 0, open: false, preview: false })).toBe('result');
		expect(afterRun({ stage: 3, open: true, preview: false })).toBe('result');
	});

	it('is the button that started what was cancelled, or the form where that is gone', () => {
		const [suggest, title] = [button(), button()];
		expect(homeOf(suggest, title)).toBe(suggest);
		expect(homeOf(button({ isConnected: false }), title)).toBe(title);
		expect(homeOf(button({ disabled: true }), title)).toBe(title);
		expect(homeOf(null, null)).toBeNull();
	});
});
