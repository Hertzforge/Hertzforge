import { describe, expect, it } from 'vitest';
import type { Role, Series, SourceClass, SpectrumView } from '$lib/protocol/types';
import { apartLook, CLASS_PATTERNS, markWords } from './apartLook';

const line = (name: string, role: Role = 'measured'): Series => ({ name, role, x: Float64Array.of(1, 2), y: Float64Array.of(1, 2) });
const view = (...series: Series[]) => ({ view: 'spectrum', title: '', x: { label: 'Frequency', unit: 'Hz', scale: 'log' }, y: { label: 'PSD', unit: 'g²/Hz', scale: 'log' }, series }) as SpectrumView;
/** What is left of a look in grayscale. */
const pattern = (style: { dash?: readonly number[]; marker?: unknown; width?: number } | undefined) => JSON.stringify([style?.dash, style?.marker, style?.width]);

describe('curves told apart without color', () => {
	it('gives each class of source a pattern of its own, and none that a limit or a profile has', () => {
		const classes = Object.values(CLASS_PATTERNS).map((p) => p.dash.join());
		expect(new Set(classes).size).toBe(4);
		const { styles } = apartLook(view(line('limit', 'limit'), line('profile', 'reference')), () => null);
		for (const s of styles) expect(classes).not.toContain(s?.dash?.join());
	});

	it('draws each source in the pattern of its class and says its class and that it is simulated', () => {
		const marks: Record<string, { class: SourceClass; simulated: boolean }> = { A: { class: 'field', simulated: false }, B: { class: 'lab', simulated: true }, C: { class: 'model', simulated: true }, D: { class: 'table', simulated: false } };
		const out = apartLook(view(line('A'), line('B'), line('C'), line('D')), (s) => marks[s.name] ?? null);
		expect(out.view.series.map((s) => s.name)).toEqual(['A: FIELD', 'B: LAB, simulated', 'C: MODEL prediction, simulated', 'D: TABLE']);
		expect(out.styles.map((s) => s?.dashName)).toEqual(['solid', 'long dashes', 'dotted', 'dash-dot']);
		// the class's own theme color, not the ramp's dark end
		expect(out.styles.every((s) => s?.offRamp && s.colorVar)).toBe(true);
		expect(markWords(marks.C)).toBe('MODEL prediction, simulated');
		expect(markWords({ ...marks.C, reached: 'expanded through mode shapes' })).toBe('MODEL prediction, simulated, expanded through mode shapes');
		// one a map to a component gave is no model's record: its routes say what gave each band
		expect(markWords({ ...marks.C, tag: 'mapped', reached: 'reached by a rigid-body map, a measured map' })).toBe('MAPPED, simulated, reached by a rigid-body map, a measured map');
	});

	it('gives no two curves the same look: sources of one class, and the limit and profile over them', () => {
		const field = { class: 'field', simulated: false } as const;
		const out = apartLook(view(...Array.from({ length: 14 }, (_, i) => line(`R${i}`)), line('limit', 'limit'), line('profile', 'reference'), line('margin', 'reference'), line('1.5 dB', 'tolerance')), () => field);
		expect(new Set(out.styles.map(pattern)).size).toBe(18);
		expect(new Set(out.styles.map((s) => `${s?.dashName} ${s?.marker}`)).size).toBe(18);
		// they are all field data, so all of one pattern: the marker and the width tell them apart
		expect(new Set(out.styles.slice(0, 14).map((s) => s?.dash?.join())).size).toBe(1);
	});

	it('colors the sources of one class apart as well, the class being the same for all', () => {
		const field = { class: 'field', simulated: false } as const;
		const several = apartLook(view(line('A'), line('B'), line('C')), () => field);
		expect(several.styles.every((s) => s?.colorVar === undefined)).toBe(true);
		expect(apartLook(view(line('A')), () => field).styles[0]?.colorVar).toBeDefined();
	});

	it('keeps 24 curves of one role apart, as a matrix of several channels draws', () => {
		const out = apartLook(view(...Array.from({ length: 24 }, (_, i) => line(`pair ${i}`, 'reference'))), () => null);
		expect(new Set(out.styles.map(pattern)).size).toBe(24);
	});

	it('gives more sources of one class than there are looks one plain look, and says so', () => {
		const field = { class: 'field', simulated: true } as const;
		const out = apartLook(view(...Array.from({ length: 24 }, (_, i) => line(`${i}X+`)), line('limit', 'limit')), (s) => (s.role === 'measured' ? field : null));
		expect(new Set(out.styles.slice(0, 24).map((s) => `${s?.dashName} ${s?.marker} ${s?.crowd}`))).toEqual(new Set(['solid null FIELD, simulated']));
		expect(out.styles[24]?.crowd).toBeUndefined();
	});

	it('names the sides of two limits of one name, and draws each its own way', () => {
		const at = (name: string, y: number): Series => ({ ...line(name, 'tolerance'), y: Float64Array.of(y, y) });
		const out = apartLook(view(line('spec', 'reference'), at('Alarm', 2), at('Alarm', 0.5)), () => null);
		expect(out.view.series.map((s) => s.name)).toEqual(['spec', 'Alarm, upper', 'Alarm, lower']);
		expect(pattern(out.styles[1])).not.toBe(pattern(out.styles[2]));
		const named = apartLook(view(at('Alarm, upper', 2), at('Alarm, lower', 0.5)), () => null);
		expect(named.view.series.map((s) => s.name)).toEqual(['Alarm, upper', 'Alarm, lower']);
	});

	it('leaves a curve that follows another to the pane', () => {
		const out = apartLook(view(line('a'), { ...line('b'), follows: 0 }), () => null);
		expect(out.styles[1]).toBeUndefined();
	});
});
