import { describe, expect, it } from 'vitest';
import { offerOperator } from './operator';

const draft = (operator = '') => ({ setup: { record: { operator } }, locked: false });

describe('the operator of a setup', () => {
	it('is who is at the station, until the person changes or clears it', () => {
		const d = draft();
		offerOperator(d, null);
		offerOperator(d, '');
		expect(d.setup.record.operator).toBe('');
		offerOperator(d, 'A. Person');
		expect(d.setup.record.operator).toBe('A. Person');
		d.setup.record.operator = '';
		offerOperator(d, 'A. Person');
		expect(d.setup.record.operator).toBe('');
		// another setup is another draft
		d.setup = { record: { operator: '' } };
		offerOperator(d, 'A. Person');
		expect(d.setup.record.operator).toBe('A. Person');
	});

	it('leaves a name that was typed, and follows the station to another person', () => {
		const typed = draft('B. Other');
		offerOperator(typed, 'A. Person');
		offerOperator(typed, 'C. Third');
		expect(typed.setup.record.operator).toBe('B. Other');
		const d = draft();
		offerOperator(d, 'A. Person');
		offerOperator(d, 'C. Third');
		expect(d.setup.record.operator).toBe('C. Third');
	});

	it('is not touched while the setup is locked', () => {
		const d = { ...draft(), locked: true };
		offerOperator(d, 'A. Person');
		expect(d.setup.record.operator).toBe('');
	});
});
