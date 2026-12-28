/** How long a refusal stays on show. */
import { describe, expect, it } from 'vitest';
import { RefusalAge } from './refusalAge';
import type { Refusal } from './words';

const refused = (reason: string) => ({ reason, code: 'refused', title: 'The Station Could Not Arm', verb: 'Arm', message: '12 inputs and 6 drives', facts: [] }) as unknown as Refusal;

describe('a refusal', () => {
	it('stays while the setup and the table are as they were, and is old once either changes', () => {
		const age = new RefusalAge();
		const r = refused('shape');
		expect(age.old(null, 'a')).toBe(false);
		expect(age.old(r, 'b')).toBe(false);
		expect(age.old(r, 'b')).toBe(false);
		expect(age.old(r, 'c')).toBe(true);
		// a new refusal is about the setup as it is now
		expect(age.old(refused('shape'), 'c')).toBe(false);
	});

	it('about a table changed under the screen outlives that change', () => {
		const age = new RefusalAge();
		const r = refused('stale_revision');
		age.old(r, '1');
		expect(age.old(r, '2')).toBe(false);
	});
});
