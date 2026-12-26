/** Add Step: work done outside the workspace, told in lines of words and sent as the service takes it. */
import { describe, expect, it } from 'vitest';
import type { ParamDescriptor } from '$lib/protocol/types';
import { handParams, handProblems, handSent } from './stepByHand';

const text = (name: string, label: string) => ({ name, label, type: 'string', default: '' }) as ParamDescriptor;
const json = (name: string, label: string) => ({ ...text(name, label), structured: 'json_object' }) as ParamDescriptor;
const PARAMS = [text('operation', 'Operation'), json('params', 'Parameters (JSON)'), json('chosen', 'Who chose each (JSON)'), text('reads', 'Read'), text('note', 'Note')];

describe('a step recorded by hand', () => {
	it('asks for its values by name, and names no JSON', () => {
		const labels = handParams(PARAMS).map((p) => p.label);
		expect(labels.join()).not.toContain('JSON');
		expect(labels[1]).toBe('Values used');
		expect(labels[3]).toMatch(/one a line/);
		expect(handParams(PARAMS)[4]).toEqual(PARAMS[4]);
	});

	it('sends the lines as the object the service takes, a number as a number', () => {
		const sent = handSent({ operation: 'Octave Bands', params: 'Bands per octave: 6\nWindow: hann, 50 % overlap\n\nRatio: 1:4', chosen: 'Window: default' }, PARAMS);
		expect(sent.operation).toBe('Octave Bands');
		expect(JSON.parse(String(sent.params))).toEqual({ 'Bands per octave': 6, Window: 'hann, 50 % overlap', Ratio: '1:4' });
		expect(JSON.parse(String(sent.chosen))).toEqual({ Window: 'default' });
		expect(handSent({ params: '', chosen: '' }, PARAMS)).toEqual({ params: '', chosen: '' });
	});

	it('still takes the object itself', () => {
		expect(handSent({ params: '{"fraction": 6}' }, PARAMS).params).toBe('{"fraction": 6}');
	});

	it('says which line is not a value, and who may have chosen one', () => {
		expect(handProblems({ params: 'Bands per octave 6' }).params).toBe('"Bands per octave 6" has no colon. Write each as name: value.');
		expect(handProblems({ params: ': 6' }).params).toBe('The value 6 has no name.');
		expect(handProblems({ params: 'A: 1\nA: 2' }).params).toBe('A is given twice.');
		expect(handProblems({ params: 'A: 1', chosen: 'B: default' }).chosen).toBe('B is not among the values used.');
		expect(handProblems({ params: 'A: 1', chosen: 'A: me' }).chosen).toBe('Write person or default for A.');
		expect(handProblems({ params: 'A: 1', chosen: 'A: Default' })).toEqual({});
		expect(handProblems({ params: '{"A": 1}', chosen: '{"A": "default"}' })).toEqual({});
	});
});
