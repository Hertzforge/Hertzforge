import { describe, expect, it } from 'vitest';
import { offerRecord } from './operator';

const draft = (operator = '') => ({ setup: { record: { operator } }, locked: false });

describe('the operator of a setup', () => {
	it('is who is at the station, until the person changes or clears it', () => {
		const d = draft();
		offerRecord(d, 'operator', null);
		offerRecord(d, 'operator', '');
		expect(d.setup.record.operator).toBe('');
		offerRecord(d, 'operator', 'A. Person');
		expect(d.setup.record.operator).toBe('A. Person');
		d.setup.record.operator = '';
		offerRecord(d, 'operator', 'A. Person');
		expect(d.setup.record.operator).toBe('');
		// another setup is another draft
		d.setup = { record: { operator: '' } };
		offerRecord(d, 'operator', 'A. Person');
		expect(d.setup.record.operator).toBe('A. Person');
	});

	it('leaves a name that was typed, and follows the station to another person', () => {
		const typed = draft('B. Other');
		offerRecord(typed, 'operator', 'A. Person');
		offerRecord(typed, 'operator', 'C. Third');
		expect(typed.setup.record.operator).toBe('B. Other');
		const d = draft();
		offerRecord(d, 'operator', 'A. Person');
		offerRecord(d, 'operator', 'C. Third');
		expect(d.setup.record.operator).toBe('C. Third');
	});

	it('is not touched while the setup is locked', () => {
		const d = { ...draft(), locked: true };
		offerRecord(d, 'operator', 'A. Person');
		expect(d.setup.record.operator).toBe('');
	});

	it('has the article of the project, which goes when the next project names none', () => {
		const d = { setup: { record: { operator: '', article: '' } }, locked: false };
		offerRecord(d, 'article', 'Bracket, part number AB-1042');
		offerRecord(d, 'operator', 'A. Person');
		expect(d.setup.record).toEqual({ operator: 'A. Person', article: 'Bracket, part number AB-1042' });
		offerRecord(d, 'article', '');
		expect(d.setup.record).toEqual({ operator: 'A. Person', article: '' });
		// a name of one's own is not the project's to take back
		offerRecord(d, 'article', 'Plate');
		d.setup.record.article = 'Plate, second build';
		offerRecord(d, 'article', '');
		expect(d.setup.record.article).toBe('Plate, second build');
	});
});
