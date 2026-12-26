import { describe, expect, it } from 'vitest';
import { withObjects } from '$lib/forms/params';
import type { ParamDescriptor, ProjectObject } from '$lib/protocol/types';
import { issuedWords, namedIssued, newestIssued, revisionsOf } from './issued';

const entry = (specification: string, revision: string, at: string, superseded_by: string | null = null) => ({ environment: 'Life', specification, event: 'Cruise', revision, derivation: `Record ${revision}`, superseded_by, at: `${at}T12:02:11+00:00`, label: `${specification}, revision ${revision}, ${at}, ${superseded_by ? `superseded by ${superseded_by}` : 'in force'}` });
const spec = (name: string, ...issued: ReturnType<typeof entry>[]) => ({ name, kind: 'specification', groups: [], ...(issued.length ? { issued } : {}) }) as unknown as ProjectObject;
const A = spec('Truck', entry('Truck', 'A', '2026-03-04', 'B'));
const B = spec('Truck Revision B', entry('Truck', 'B', '2026-03-05'));
const OBJECTS = [spec('Draft'), A, B, spec('Lid Limit (2)', entry('Lid', 'A', '2026-03-01'))];

describe('an issued revision', () => {
	it('is named by its letter, its date and its standing, the ones in force first', () => {
		expect(revisionsOf(OBJECTS).map((each) => each.label)).toEqual(['Truck, revision B, 2026-03-05, in force', 'Lid, revision A, 2026-03-01, in force', 'Truck, revision A, 2026-03-04, superseded by B']);
		expect(issuedWords(B)).toBe('Truck, revision B, 2026-03-05, in force');
		expect(issuedWords(spec('Draft'))).toBeNull();
	});
	it('is so named in a list to choose from, with the name of its object where that says something else', () => {
		const p = { name: 'specification', label: 'Specification', type: 'enum', options_from: 'objects:specification' } as ParamDescriptor;
		expect(withObjects([p], OBJECTS)[0].options).toEqual([
			{ value: 'Draft', label: 'Draft' },
			{ value: 'Truck', label: 'Truck, revision A, 2026-03-04, superseded by B' },
			{ value: 'Truck Revision B', label: 'Truck, revision B, 2026-03-05, in force' },
			{ value: 'Lid Limit (2)', label: 'Lid Limit (2), issued as Lid, revision A, 2026-03-01, in force' }
		]);
		expect(withObjects([{ ...p, issued: true }], OBJECTS)[0].options!.map((o) => o.value), 'in force first where only what is issued is asked for').toEqual(['Truck Revision B', 'Lid Limit (2)', 'Truck', 'Draft']);
	});
	it('orders what is offered the same way, and says a name once', () => {
		expect(newestIssued([{ issued: A.issued![0] }, { issued: B.issued![0] }]).map((each) => each.issued.revision)).toEqual(['B', 'A']);
		expect(namedIssued('Truck Revision B', B.issued![0])).toBe('Truck, revision B, 2026-03-05, in force');
	});
});
