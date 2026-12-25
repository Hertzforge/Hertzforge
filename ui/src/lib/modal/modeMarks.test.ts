import { describe, expect, it } from 'vitest';
import { DASH_STYLES } from '$lib/viz/roles';
import { modeMarks } from './modeMarks';

describe('the confirmed modes on the fit plot', () => {
	it('are a dotted line at each mode, labeled with its frequency as the table shows it', () => {
		const marks = modeMarks([{ frequency: 1129.341 }, { frequency: 1131.2 }, { frequency: 87.65432 }]);
		expect(marks.lines.map((l) => l.x)).toEqual([1129.341, 1131.2, 87.65432]);
		expect(marks.lines.map((l) => l.label)).toEqual(['1129.3 Hz', '1131.2 Hz', '87.654 Hz']);
		expect(marks.lines.every((l) => l.dash === DASH_STYLES.dotted.dash)).toBe(true);
		expect(marks.lines[0].dash?.length).toBeGreaterThan(0);
		expect(marks.points).toEqual([]);
		expect(marks.box).toEqual([]);
	});

	it('draw nothing before a mode is confirmed', () => {
		expect(modeMarks([]).lines).toEqual([]);
	});
});
