import { describe, expect, it } from 'vitest';
import type { ParamDescriptor, ProjectObject } from '$lib/protocol/types';
import { commaSaid, notItsUnit, shareOf, waitsFor } from './params';
import { defaultFor, defaultValues, hasObjectsFor, objectKinds, objectVerb, withSettings, withUnitsSent, parseNumber, parseQuantity, rangeHint, otherUnit, readIn, readNumber, readNote, reconcile, sendable, shownNow, rescaled, rescaledQuantities, validate, validateAll, withDisplayLengths, withFieldWords, withDisplayQuantities, withObjects, withUnit } from './params';
import type { ParamValues } from './params';
import { refusedAsked, whyNone } from './told';

const tol: ParamDescriptor = { name: 'tolerance_db', label: 'Tolerance', type: 'number', unit: 'dB', default: 3, min: 0.5, max: 6, step: 0.5 };
const avg: ParamDescriptor = { name: 'averages', label: 'Averages', type: 'integer', default: 64, min: 8, max: 512 };
const mode: ParamDescriptor = {
	name: 'mode',
	label: 'Mode',
	type: 'enum',
	options: [
		{ value: 'a', label: 'A' },
		{ value: 'b', label: 'B' }
	]
};
const flag: ParamDescriptor = { name: 'unity', label: 'Unity', type: 'boolean', default: true };
const label: ParamDescriptor = { name: 'label', label: 'Label', type: 'string' };

describe('defaults', () => {
	it('uses valid defaults as given', () => {
		expect(defaultValues([tol, avg, mode, flag])).toEqual({ tolerance_db: 3, averages: 64, mode: '', unity: true });
	});

	it('starts a second object param of the same objects on another object', () => {
		const sets: ParamDescriptor[] = [
			{ name: 'first', label: 'Basis', type: 'enum', options_from: 'objects:shape_set', options: [{ value: 'A', label: 'A' }, { value: 'B', label: 'B' }] },
			{ name: 'second', label: 'Compared', type: 'enum', options_from: 'objects:shape_set', options: [{ value: 'A', label: 'A' }, { value: 'B', label: 'B' }] },
			{ name: 'geometry', label: 'Geometry', type: 'enum', options_from: 'objects:geometry', options: [{ value: 'G', label: 'G' }] }
		];
		expect(defaultValues(sets)).toEqual({ first: 'A', second: 'B', geometry: 'G' });
		const one = sets.map((p) => (p.options_from === 'objects:shape_set' ? { ...p, options: [{ value: 'A', label: 'A' }] } : p));
		expect(defaultValues(one)).toEqual({ first: 'A', second: 'A', geometry: 'G' });
	});

	it('offers (none) first for an optional object param, and does not hide the tool for want of one', () => {
		const levels: ParamDescriptor = { name: 'levels', label: 'Q read off', type: 'enum', default: '', options_from: 'objects:sine_level_set' };
		const [filled] = withObjects([levels], [{ name: 'Levels', kind: 'sine_level_set', groups: [] }]);
		expect(filled.options).toEqual([
			{ value: '', label: '(none)' },
			{ value: 'Levels', label: 'Levels' }
		]);
		expect(defaultValues([filled])).toEqual({ levels: '' });
		expect(hasObjectsFor(withObjects([levels], []))).toBe(true);
	});

	it('does not offer a refresh of an article model, which nothing is tailored to', () => {
		const model: ParamDescriptor = { name: 'article_model', label: 'Article model', type: 'enum', options_from: 'objects:article_model' };
		const refresh = { name: 'After Run 3', kind: 'article_model', groups: [], refresh_of: 'sha256:0' };
		expect(withObjects([model], [refresh, { name: 'Bracket', kind: 'article_model', groups: [] }])[0].options).toEqual([{ value: 'Bracket', label: 'Bracket' }]);
		expect(hasObjectsFor(withObjects([model], [refresh]))).toBe(false);
	});

	it('says what blank stands for where the label does', () => {
		const sines: ParamDescriptor = { name: 'tones', label: 'Sines (blank: those lifted last)', type: 'enum', default: '', options_from: 'objects:sine_level_set' };
		expect(withObjects([sines], [])[0].options).toEqual([{ value: '', label: '(those lifted last)' }]);
	});

	it('starts two optional params of the same objects both on (none)', () => {
		const optional = (name: string): ParamDescriptor => ({ name, label: name, type: 'enum', default: '', options_from: 'objects:geometry' });
		const filled = withObjects([optional('known'), optional('model')], [{ name: 'Layout', kind: 'geometry', groups: [] }, { name: 'Model', kind: 'geometry', groups: [] }]);
		expect(defaultValues(filled)).toEqual({ known: '', model: '' });
		// a required one after them still starts on the first object, which (none) has not taken
		const required: ParamDescriptor = { name: 'geometry', label: 'Geometry', type: 'enum', options_from: 'objects:geometry' };
		const mixed = withObjects([optional('known'), required, optional('model')], [{ name: 'Layout', kind: 'geometry', groups: [] }]);
		expect(defaultValues(mixed)).toEqual({ known: '', geometry: 'Layout', model: '' });
	});

	it('falls back sensibly when a default is missing or invalid', () => {
		expect(defaultFor({ ...tol, default: undefined })).toBe(0.5);
		expect(defaultFor({ ...tol, default: 99 })).toBe(6);
		expect(defaultFor({ ...avg, default: 2.5 })).toBe(8);
		expect(defaultFor({ ...mode, default: 'nope' })).toBe('a');
		expect(defaultFor({ ...flag, default: undefined })).toBe(false);
		expect(defaultFor(label)).toBe('');
	});
});

describe('validation', () => {
	it('checks numbers against their range, in words', () => {
		expect(validate(tol, 3)).toBeNull();
		expect(validate(tol, 7)).toBe('Between 0.5 and 6 dB.');
		expect(validate(tol, NaN)).toBe('Enter a number.');
		expect(validate({ ...tol, max: undefined }, 0.1)).toBe('At least 0.5 dB.');
	});

	it('requires whole numbers for integers', () => {
		expect(validate(avg, 64)).toBeNull();
		expect(validate(avg, 64.5)).toBe('Enter a whole number.');
	});

	it('requires enum values from the options', () => {
		expect(validate(mode, 'b')).toBeNull();
		expect(validate(mode, 'c')).toBe('Choose one of the options.');
	});

	it('collects every error by name', () => {
		expect(validateAll([tol, avg, flag], { tolerance_db: 9, averages: 64, unity: 'yes' as unknown as boolean })).toEqual({
			tolerance_db: 'Between 0.5 and 6 dB.',
			unity: 'Choose on or off.'
		});
	});
});

describe('parsing and hints', () => {
	it('parses typed numbers strictly', () => {
		expect(parseNumber(' 2.5 ')).toBe(2.5);
		expect(parseNumber('-3')).toBe(-3);
		expect(parseNumber('−3')).toBe(-3);
		expect(parseNumber('1e-3')).toBe(0.001);
		expect(parseNumber('')).toBeNaN();
		expect(parseNumber('3 dB')).toBeNaN();
		expect(parseNumber('1.2.3')).toBeNaN();
	});

	it('describes ranges', () => {
		expect(rangeHint(tol)).toBe('0.5 to 6 dB');
		expect(rangeHint(flag)).toBeNull();
	});

	it('keeps still-valid values when the options change', () => {
		const prev = { mode: 'b', tolerance_db: 4 };
		expect(reconcile([mode, tol], prev)).toEqual({ mode: 'b', tolerance_db: 4 });
		expect(reconcile([{ ...mode, options: [{ value: 'x', label: 'X' }] }, tol], prev)).toEqual({ mode: '', tolerance_db: 4 });
	});
});

describe('object params', () => {
	const data: ParamDescriptor = { name: 'data', label: 'Data', type: 'enum', options_from: 'objects:psd|frf' };
	const objects: ProjectObject[] = [
		{ name: 'Channel Table', kind: 'channel_table', groups: [] },
		{ name: 'Run FRFs', kind: 'frf', groups: [] },
		{ name: 'Run PSDs', kind: 'psd', groups: [] }
	];

	it('lists the project\'s objects of the kinds a param takes, in the project\'s order', () => {
		expect(objectKinds(data)).toEqual(['psd', 'frf']);
		const [filled] = withObjects([data], objects);
		expect(filled.options?.map((o) => o.value)).toEqual(['Run FRFs', 'Run PSDs']);
		expect(defaultFor(filled)).toBe('Run FRFs');
		expect(validate(filled, 'Run PSDs')).toBeNull();
		expect(validate(filled, 'Channel Table')).toBe('Choose one of the options.');
	});

	it('says which kind is missing when the project has none', () => {
		const [filled] = withObjects([{ ...data, options_from: 'objects:shape_set' }], objects);
		expect(validate(filled, '')).toBe('The project has no shape set.');
	});

	it('leaves other params alone', () => {
		const number: ParamDescriptor = { name: 'n', label: 'N', type: 'number' };
		expect(withObjects([number], objects)[0]).toBe(number);
	});

	it('lists the objects a verb applies to, by the verbs the summary gives each', () => {
		const source: ParamDescriptor = { name: 'source', label: 'Source', type: 'enum', options_from: 'verb:integrate' };
		const histories: ProjectObject[] = [
			{ name: 'Forces', kind: 'time_history', groups: [], verbs: ['filter_data'] },
			{ name: 'Accels', kind: 'time_history', groups: [], verbs: ['integrate', 'filter_data'] },
			{ name: 'Older', kind: 'time_history', groups: [] }
		];
		expect(objectVerb(source)).toBe('integrate');
		const [filled] = withObjects([source], histories);
		expect(filled.options?.map((o) => o.value)).toEqual(['Accels']);
		const [none] = withObjects([source], histories.slice(0, 1));
		expect(validate(none, '')).toBe('Nothing in the project takes this.');
	});

	it('says a tool has nothing to run on when an object param lists nothing', () => {
		const rate: ParamDescriptor = { name: 'rate', label: 'Rate', type: 'number' };
		expect(hasObjectsFor(withObjects([data, rate], objects))).toBe(true);
		expect(hasObjectsFor(withObjects([{ ...data, options_from: 'objects:shape_set' }, rate], objects))).toBe(false);
		expect(hasObjectsFor(withObjects([{ ...data, options_from: 'verb:integrate' }], objects))).toBe(false);
		expect(hasObjectsFor([rate])).toBe(true);
	});
});

describe('setting params', () => {
	const params: ParamDescriptor[] = [
		{ name: 'source', label: 'Source', type: 'enum', options_from: 'objects:time_history' },
		{ name: 'frame_length', label: 'Frame', type: 'integer', default: 4096, min: 2, setting: 'averaging.frame_length' },
		{ name: 'window', label: 'Window', type: 'enum', default: 'hann', setting: 'averaging.window', options: [{ value: 'hann', label: 'Hann' }, { value: 'flattop', label: 'Flat top' }] }
	];
	const run: ProjectObject = { name: 'Run', kind: 'time_history', groups: [], settings: { averaging: { frame_length: 8192, window: 'flattop' } } };

	it('opens on the settings the source object holds', () => {
		const out = withSettings(params, { source: 'Run', frame_length: 4096, window: 'hann' }, run);
		expect(out).toEqual({ source: 'Run', frame_length: 8192, window: 'flattop' });
	});

	it('keeps the values where the object has no such setting, or one the param would refuse', () => {
		const bare: ProjectObject = { name: 'Bare', kind: 'time_history', groups: [] };
		expect(withSettings(params, { source: 'Bare', frame_length: 2048, window: 'hann' }, bare).frame_length).toBe(2048);
		const odd: ProjectObject = { ...run, settings: { averaging: { frame_length: 1, window: 'bartlett' } } };
		expect(withSettings(params, { source: 'Run', frame_length: 2048, window: 'hann' }, odd)).toEqual({ source: 'Run', frame_length: 2048, window: 'hann' });
	});
});

describe('lengths typed in the display system', () => {
	const width: ParamDescriptor = { name: 'width_x', label: 'Width along X', type: 'number', unit: 'm', default: 1, length: true };
	const widths: ParamDescriptor = { name: 'widths', label: 'Widths [m] (empty keeps it)', type: 'string', default: '', length: true };
	const sizes: ParamDescriptor = { name: 'sizes', label: 'A size per piece [m], as "3: 0.01"', type: 'string', default: '', length: true };
	const angle: ParamDescriptor = { name: 'angle_x', label: 'Angle', type: 'number', unit: 'deg', default: 0 };

	it('names the display unit, for the unit and in the label', () => {
		const [w, ws, a] = withDisplayLengths([width, widths, angle], 'in');
		expect(w.unit).toBe('in');
		expect(ws.label).toBe('Widths [in] (empty keeps it)');
		expect(ws.unit).toBeUndefined();
		expect(a).toBe(angle);
	});

	it('names the display unit where the service sent another', () => {
		const [ws] = withDisplayLengths([{ ...widths, label: 'Widths [in] (empty keeps it)' }], 'mm');
		expect(ws.label).toBe('Widths [mm] (empty keeps it)');
	});

	it('sends a quantity with the unit it is shown in, and leaves one typed with its own', () => {
		const speed: ParamDescriptor = { name: 'velocity', label: 'Velocity', type: 'number', unit: 'in/s', default: 1.778, default_unit: 'm/s', quantity: 'velocity' };
		const shown = [...withDisplayQuantities([speed], { velocity: { unit: 'in/s', to_si: 0.0254 } }), width];
		const opened = defaultValues(shown);
		expect(opened).toEqual({ velocity: 70, width_x: 1 });
		expect(withUnitsSent(shown, opened)).toEqual({ velocity: '70 in/s', width_x: 1 });
		expect(withUnitsSent(shown, { velocity: '2 m/s', width_x: 1 })).toEqual({ velocity: '2 m/s', width_x: 1 });
	});

	it('names no unit on an undefined geometry', () => {
		const [w, ws] = withDisplayLengths([width, widths], null);
		expect(w.unit).toBeUndefined();
		expect(ws.label).toBe('Widths (empty keeps it)');
	});

	it('keeps the same length when the system changes, a piece id staying what it is', () => {
		const ratio = 0.0254;
		const out = rescaled([width, widths, sizes, angle], { width_x: 2, widths: '1, 2 3', sizes: '3: 100, 5: 50', angle_x: 90 }, ratio);
		expect(out.width_x).toBeCloseTo(0.0508);
		expect(out.widths).toBe('0.0254, 0.0508 0.0762');
		expect(out.sizes).toBe('3: 2.54, 5: 1.27');
		expect(out.angle_x).toBe(90);
	});

	it('leaves a field left empty empty', () => {
		expect(rescaled([widths], { widths: '' }, 0.0254).widths).toBe('');
	});
});

describe('a quantity typed in the display system', () => {
	// Brandon, 2026-11-11: a mate's stiffness was asked for in N/m with inches on screen
	const stiffness = { name: 'k', label: 'Normal stiffness', type: 'number', default: 1e6, unit: 'N/m', quantity: 'force/length' } as ParamDescriptor;
	const plain = { name: 'n', label: 'Count', type: 'number', default: 3, unit: 'N/m' } as ParamDescriptor;
	const units = { 'force/length': { unit: 'lbf/in', to_si: 175.1268352464764 } };

	it('shows its unit and its default in the system', () => {
		const [k, n] = withDisplayQuantities([stiffness, plain], units);
		expect(k.unit).toBe('lbf/in');
		expect(k.default).toBe(5710);
		expect(n).toBe(plain);
	});

	it('is left in SI when the system has no unit for it', () => {
		expect(withDisplayQuantities([stiffness], {})[0]).toBe(stiffness);
	});

	it('holds the same stiffness when the system changes', () => {
		const out = rescaledQuantities([stiffness, plain], { k: 1000, n: 3 }, { 'force/length': 175.1268352464764 });
		expect(out.k).toBeCloseTo(175126.8352, 3);
		expect(out.n).toBe(3);
	});

	it('says the unit a bare number in a text of amounts is read in as the form shows it, and no name of the code', () => {
		const text = { name: 'v', label: 'Velocity change', type: 'string', quantity: 'velocity', unit: 'm/s', reads: "a bare number is in the project's display unit of velocity, in/s unless `units.system` has set another; or type the unit, \"100 in/s\"" } as ParamDescriptor;
		expect(readIn([text], undefined)).toEqual({ v: 'A bare number is read as m/s; or type the unit, "100 in/s".' });
	});

	it('holds the same amounts in a text of several when the system changes, and leaves those typed with their unit and the names', () => {
		const text = { name: 'v', label: 'Velocity change', type: 'string', quantity: 'velocity' } as ParamDescriptor;
		const after = (v: string) => rescaledQuantities([text], { v }, { velocity: 0.0254 }).v;
		expect(after('100')).toBe('2.54');
		expect(after('1Z+ 100, 2Z+ -1 m/s, 3Z+ -1e2')).toBe('1Z+ 2.54, 2Z+ -1 m/s, 3Z+ -2.54');
		expect(after('Drop 2: 100; Taxi: 1 g\nRun, 3: 50')).toBe('Drop 2: 2.54; Taxi: 1 g\nRun, 3: 1.27');
		for (const same of ['', '100 in/s', '1Z+', '1Z+ -']) expect(after(same)).toBe(same);
	});
});

describe("a row's names for its fields", () => {
	const length = (name: string, label: string): ParamDescriptor => ({ name, label, type: 'number', unit: 'in', default: 0, step: 0.001, length: true });
	const params = [length('x', 'X'), length('y', 'Y'), length('z', 'Z'), { name: 'placement_cs', label: 'Placement CS', type: 'integer', default: 0 } as ParamDescriptor];
	const fields = { placement_cs: { '2': { x: { label: 'R' }, y: { label: 'θ', unit: '°', step: 1 }, z: { label: 'Z' } } } };

	it('are the ones of the value the form holds', () => {
		const [x, y, z, cs] = withFieldWords(params, fields, { placement_cs: 2 });
		expect([x.label, y.label, z.label]).toEqual(['R', 'θ', 'Z']);
		expect([x.unit, y.unit, z.unit]).toEqual(['in', '°', 'in']);
		expect(y.step).toBe(1);
		expect(x.step).toBe(0.001);
		expect(cs).toBe(params[3]);
	});

	it('leave a value the row does not name, and a row without any, as they were', () => {
		expect(withFieldWords(params, fields, { placement_cs: 1 })).toEqual(params);
		expect(withFieldWords(params, undefined, { placement_cs: 2 })).toEqual(params);
	});

	it('make an angle no length, so a change of units keeps its number', () => {
		const held = { x: 2, y: 45, z: 1, placement_cs: 2 };
		expect(rescaled(withFieldWords(params, fields, held), held, 25.4)).toEqual({ x: 50.8, y: 45, z: 25.4, placement_cs: 2 });
	});
});

describe('a physical quantity typed with its unit', () => {
	const accel = { name: 'a', label: 'Acceleration', type: 'number', unit: 'g', quantity: 'acceleration', min: 0, max: 50, reads: "a bare number is in the project's display unit" } as ParamDescriptor;

	it('is the text as typed, and a bare number a number', () => {
		expect(['100 m/s^2', ' 0.25in ', '-1e3 N', '−2 g', '12', 'abc', ''].map(parseQuantity)).toEqual(['100 m/s^2', '0.25in', '-1e3 N', '-2 g', 12, NaN, NaN]);
		expect(withUnit('1.5e-3 (g/m)^2/Hz')).toEqual({ number: 0.0015, unit: '(g/m)^2/Hz' });
		expect(withUnit('12')).toBeNull();
	});

	it('is valid only in a form that takes a unit, for a param that is a quantity', () => {
		expect(validate(accel, '100 m/s^2', true)).toBeNull();
		expect(validate(accel, '100 m/s^2')).toBe('Enter a number.');
		expect(validate({ ...accel, reads: undefined }, '100 m/s^2', true)).toBe('Enter a number.');
		expect(validate(accel, NaN, true)).toBe('Enter a number, with its unit or without.');
		expect(validate(accel, 60, true)).toBe('Between 0 and 50 g.');
	});

	it('says the unit a bare number is read in, in the words the form shows it with', () => {
		const said = readIn(
			[accel, { name: 'n', label: '', type: 'number' }, { name: 'l', label: '', type: 'number', length: true, reads: 'x' }, { name: 'p', label: '', type: 'string', length: true, reads: 'in `units.system`' }, { name: 'd', label: '', type: 'number', reads: 'a bare number is in V' }],
			'in'
		);
		expect(said).toEqual({
			a: 'No unit typed: read as g.',
			l: 'Read in the numbers of the geometry, whose units are not defined. Type no unit.',
			p: "No unit typed: read as in, or as the geometry's own numbers where its units are not defined.",
			d: 'A bare number is in V.'
		});
	});

	it('is left alone when the display system changes, where a bare length is not', () => {
		const lengths = ['a', 'b', 'c', 'd'].map((name) => ({ name, label: '', type: 'string', length: true }) as ParamDescriptor);
		expect(rescaled(lengths, { a: '0.25 in', b: '0, -73, 38.1 mm', c: '1, 2', d: '1e-3' }, 10)).toEqual({ a: '0.25 in', b: '0, -73, 38.1 mm', c: '10, 20', d: '0.01' });
	});
});

describe('a number typed with the unit its field is in', () => {
	it('is the number, where the unit is that of the field', () => {
		expect(readNumber(tol, '1 dB')).toBe(1);
		expect(readNumber(tol, '3dB')).toBe(3);
		expect(readNumber(tol, '3 db')).toBe(3);
		expect(readNumber(tol, '2.5')).toBe(2.5);
		expect(readNumber({ ...tol, unit: 'Hz' }, '20 Hz')).toBe(20);
		// a prefix is another unit
		expect(readNumber({ ...tol, unit: 'MHz' }, '3 mHz')).toBeNaN();
	});

	it('is refused with another unit, naming the one of the field', () => {
		expect(readNumber(tol, '3 Hz')).toBeNaN();
		expect(otherUnit(tol, '3 Hz')).toBe('Enter a number in dB, not in Hz.');
		expect(otherUnit(tol, '3 dB')).toBeNull();
		expect(otherUnit(tol, 'three')).toBeNull();
		expect(otherUnit(avg, '3 Hz')).toBe('Enter a number with no unit, not in Hz.');
	});
});

describe('the words under a field on the unit a number is read in', () => {
	it('follow what is typed', () => {
		const hz = { ...tol, unit: 'Hz', reads: 'a bare number is in Hz' };
		const said = readIn([hz], undefined).tolerance_db;
		expect(readNote(hz, said, 20)).toBe('No unit typed: read as Hz.');
		expect(readNote(hz, said, '0.02 kHz')).toBe('Read in kHz, as typed.');
		// a unit of something else is refused at once, and one not known here is not said to be read
		const range = { ...hz, unit: 'g', quantity: 'acceleration', reads: 'a bare number is in g' };
		expect(readNote(range, said, '10 V')).toBe('');
		expect(validate(range, '10 V', true)).toBe('V is a unit of voltage. Enter this in g, or in another unit of acceleration.');
		expect(readNote(range, said, '10 furlong/s^2')).toBe('Whether furlong/s^2 fits here is checked when this is run.');
		expect(readNote({ ...label, length: true }, 'No unit typed: read as in.', '1: 5 mm, 2: 6 mm')).toBe('');
	});
});

describe('what a number is refused for as it is typed', () => {
	const hz = { name: 'low', label: 'Low', type: 'number', unit: 'Hz', reads: 'frequency', min: 0 } as unknown as ParamDescriptor;

	it('says of a unit that measures another thing what it is, and what to type', () => {
		expect(validate(hz, '20 kg', true)).toBe('kg is a unit of mass. Enter this in Hz, or in another unit of frequency.');
		expect([validate(hz, '0.02 kHz', true), validate(hz, '20 furlongs', true)]).toEqual([null, null]);
	});

	it('says of a decimal comma how to write it', () => {
		expect(notItsUnit(hz, '1,5')).toBe('A comma stands between the digits: write 15 without a separator, or 1.5 if a decimal comma was meant.');
		expect(notItsUnit(hz, '1.5')).toBeNull();
	});

	it('never makes 1.2 of 1,200, in any form', () => {
		const said = 'A comma stands between the digits: write 1200 without a separator, or 1.2 if a decimal comma was meant.';
		const count = { name: 'n', label: 'Count', type: 'integer', min: 1 } as ParamDescriptor;
		const bare = { name: 'k', label: 'Factor', type: 'number' } as ParamDescriptor;
		expect(validate(hz, '1,200', true)).toBe(said);
		expect(validate(hz, '1,200 Hz', true)).toBe('A comma stands between the digits: write 1200 Hz without a separator, or 1.2 Hz if a decimal comma was meant.');
		for (const p of [count, bare, { ...hz, reads: undefined } as ParamDescriptor]) {
			expect(Number.isNaN(parseNumber('1,200'))).toBe(true);
			expect(commaSaid(p, '1,200')).toBe(said);
		}
		expect(commaSaid(bare, '1,234,567')).toBe('Commas stand between the digits: write 1234567 without separators.');
		expect([commaSaid(bare, '1.2'), commaSaid(bare, ''), commaSaid({ ...bare, type: 'string' } as ParamDescriptor, '1,200')]).toEqual([null, null, null]);
	});

	it('reads a share in percent as the fraction it is, and nothing else so', () => {
		const share = { name: 'coverage', label: 'Coverage', type: 'number', min: 0.5, max: 0.999, default: 0.95 } as ParamDescriptor;
		expect([shareOf(share, '95 %'), shareOf(share, '95'), shareOf(share, '0.95'), shareOf(share, '950')]).toEqual([0.95, 0.95, null, null]);
		expect(shareOf(hz, '95 %')).toBeNull();
	});
});

describe('a needed choice of fixed values with no default', () => {
	const signs: ParamDescriptor = { name: 'two_people', label: 'Who signs', type: 'enum', options: [{ value: 'required', label: 'Two people' }, { value: 'not_required', label: 'One person may give both' }] };
	it('opens with neither chosen, and is not valid until one is', () => {
		expect(defaultFor(signs)).toBe('');
		expect(validateAll([signs], defaultValues([signs]))).toHaveProperty('two_people');
		expect(reconcile([signs], undefined)).toEqual({ two_people: '' });
		expect(reconcile([signs], { two_people: 'required' })).toEqual({ two_people: 'required' });
	});
	it('is named as what the form waits for, until one is chosen', () => {
		expect(waitsFor([signs, { ...signs, name: 'how', default: 'required' }], { two_people: '', how: 'required' })).toBe('Still needed: "Who signs".');
		expect(waitsFor([signs], { two_people: 'required' })).toBeNull();
	});
	it('names an object nobody has picked with them, and not a list that holds none', () => {
		const data: ParamDescriptor = { name: 'source', label: 'Source', type: 'enum', options_from: 'objects:psd' };
		const [some] = withObjects([data], [{ name: 'A', kind: 'psd', groups: [] }]);
		expect(waitsFor([some, signs], { source: '', two_people: '' })).toBe('Still needed: "Source"; "Who signs".');
		expect(waitsFor([some], { source: 'A' })).toBeNull();
		const [none] = withObjects([data], []);
		expect(waitsFor([none], { source: '' })).toBeNull();
	});
	it('names every field that is needed and blank with them, in the order of the form', () => {
		const name = { name: 'name', label: 'Name', type: 'string' } as ParamDescriptor;
		const mass = { name: 'mass', label: 'Mass (kg)', type: 'number' } as ParamDescriptor;
		const note = { name: 'note', label: 'Note', type: 'string', optional: true } as ParamDescriptor;
		const all = [name, signs, mass, note];
		expect(waitsFor(all, { name: ' ', two_people: '', mass: NaN, note: '' }, ['name', 'two_people', 'mass'])).toBe('Still needed: "Name"; "Who signs"; "Mass".');
		expect(waitsFor(all, { name: 'A', two_people: 'required', mass: 0, note: '' }, ['name', 'two_people', 'mass'])).toBeNull();
	});
	it('leaves a list of the project\'s objects on the first of them', () => {
		const [data] = withObjects([{ name: 'source', label: 'Data', type: 'enum', options_from: 'objects:psd' }], [{ name: 'A', kind: 'psd', groups: [] }]);
		expect(defaultFor(data)).toBe('A');
	});
});

describe('a refusal that names no field', () => {
	const at = (words: string, values: ParamValues) => refusedAsked(words, [{ name: 'low', label: 'From', type: 'number', unit: 'Hz' }, { name: 'high', label: 'To', type: 'number', unit: 'Hz' }], values);
	const WORDS = 'A spectrum is computed here to 20000 Hz, and 60000 Hz was asked for.';
	it('is at the one field that holds the value it says was asked for', () => {
		expect(at(WORDS, { low: 20, high: 60000 })).toEqual({ high: WORDS });
		expect(at(WORDS, { low: 60000, high: 60000 })).toEqual({});
		expect(at('It cannot be done.', { low: 20, high: 60000 })).toEqual({});
	});
});

describe('a list of issued specifications with nothing in it', () => {
	const issued = { name: 'specification', label: 'Specification', type: 'enum', options_from: 'verb:issue_to_shock', issued: true, issued_elsewhere: [{ options_from: 'verb:issued_other', says: 'Not this one.' }, { options_from: 'verb:issued_shock_specification', says: 'What is issued is a shock specification: use Issue to SRS.' }] } as unknown as ParamDescriptor;
	const held = (verbs: string[]) => [{ name: 'S', kind: 'shock_specification', groups: [], verbs }] as unknown as ProjectObject[];
	it('says where what is issued goes, and not that nothing is issued', () => {
		expect(whyNone(withObjects([issued], held(['issued_shock_specification']))[0])).toBe('What is issued is a shock specification: use Issue to SRS.');
		expect(whyNone(withObjects([issued], held([]))[0])).toContain('No specification of this kind is issued yet.');
	});
});

describe('a field a choice governs', () => {
	const kind: ParamDescriptor = { name: 'kind', label: 'Filter', type: 'enum', default: 'low', options: [{ value: 'low', label: 'Low-pass' }, { value: 'high', label: 'High-pass' }, { value: 'band', label: 'Band-pass' }] };
	const edge: ParamDescriptor = { name: 'edge', label: 'Low edge', type: 'number', default: 10, min: 0, shown_with: ['kind', 'high', 'band'] };
	it('is in the form for each choice it is listed with, and no other', () => {
		expect(['low', 'high', 'band'].map((k) => shownNow(edge, { kind: k }))).toEqual([false, true, true]);
		expect(shownNow(kind, {})).toBe(true);
		// what waits on a choice that is itself out of the form is out of it too
		const width = { name: 'width', label: 'Width', type: 'number', shown_with: ['band', 'wide'] } as unknown as ParamDescriptor;
		const band = { name: 'band', label: 'Band', type: 'enum', shown_with: ['kind', 'band'] } as unknown as ParamDescriptor;
		expect(['band', 'low'].map((k) => shownNow(width, { kind: k, band: 'wide' }, [kind, band, width]))).toEqual([true, false]);
	});
	it('stops the form only while it can be seen, and goes as its default when it cannot be mended', () => {
		expect(validateAll([kind, edge], { kind: 'band', edge: NaN })).toHaveProperty('edge');
		expect(validateAll([kind, edge], { kind: 'low', edge: NaN })).toEqual({});
		expect(sendable([kind, edge], { kind: 'low', edge: NaN })).toEqual({ kind: 'low', edge: 10 });
		// a usable value is kept, so a change of kind and back loses nothing
		expect(sendable([kind, edge], { kind: 'low', edge: 25 })).toEqual({ kind: 'low', edge: 25 });
	});
});
