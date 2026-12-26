import { describe, expect, it } from 'vitest';
import { theme } from '$lib/theme/theme.svelte';
import { PAIR_COLORS, ROLE_STYLES, roleWords, seriesLooks } from './roles';

describe('series looks', () => {
	it('draws a series in the pattern it is sent, whatever its color', () => {
		const [plain, dashed, dotted] = seriesLooks([{ role: 'measured' }, { role: 'tolerance', dash: [8, 5], dash_name: 'dashed' }, { role: 'abort', dash: [2, 3], dash_name: 'dotted' }]);
		expect(plain.style.dash).toEqual([]);
		expect(dashed.style.dash.length && dotted.style.dash.length).toBeTruthy();
		expect(dashed.style.dash).not.toEqual(dotted.style.dash);
		expect([dashed.style.styleName, dotted.style.styleName]).toEqual(['dashed', 'dotted']);
	});

	it('steps measured series through the blue family', () => {
		const looks = seriesLooks([{ role: 'measured' }, { role: 'measured' }, { role: 'reference' }]);
		expect(looks.map((l) => l.colorVar)).toEqual(['--series-measured', '--series-measured-2', '--series-reference']);
		expect(looks.every((l) => !l.follows)).toBe(true);
	});

	it('draws a follower dashed in its measurement\'s color, just above it', () => {
		const looks = seriesLooks([{ role: 'measured' }, { role: 'measured' }, { role: 'measured', follows: 0 }, { role: 'measured', follows: 1 }]);
		expect(looks[2].colorVar).toBe(looks[0].colorVar);
		expect(looks[3].colorVar).toBe(looks[1].colorVar);
		expect(looks[2].style.dash).toEqual(ROLE_STYLES.reference.dash);
		expect(looks[2].style.z).toBeGreaterThan(looks[0].style.z);
		expect(looks[2].follows && looks[3].follows).toBe(true);
	});

	it('draws two lines alone, one following the other, solid in the comparison pair and lists both', () => {
		// viridis' fifth and ninth stops, far apart in lightness as well as hue, on either theme
		expect(PAIR_COLORS).toEqual(['#2a788e', '#7ad151']);
		for (const resolved of ['dark', 'light'] as const) {
			theme.resolved = resolved;
			const looks = seriesLooks([{ role: 'measured' }, { role: 'measured', follows: 0 }]);
			expect(looks.map((l) => l.color)).toEqual(['#2a788e', '#7ad151']);
			expect(looks.map((l) => l.style.dash)).toEqual([[], []]);
			expect(looks.some((l) => l.follows)).toBe(false);
			expect(looks[1].style.z).toBeGreaterThan(looks[0].style.z);
		}
		theme.resolved = 'dark';
	});

	it('keeps solid and dashed in one color where several lines are compared, or two are not', () => {
		const two = seriesLooks([{ role: 'measured' }, { role: 'measured' }]);
		expect(two.every((l) => l.color === undefined && !l.follows)).toBe(true);
		const pairs = seriesLooks([{ role: 'measured' }, { role: 'measured', follows: 0 }, { role: 'measured' }, { role: 'measured', follows: 2 }]);
		expect(pairs[1].follows && pairs[3].follows).toBe(true);
		expect(pairs[1].style.dash).toEqual(ROLE_STYLES.reference.dash);
		// a color the service sends for either line is kept, and the pair rule stands aside
		const given = seriesLooks([{ role: 'measured', color: '#e69f00' }, { role: 'measured', follows: 0 }]);
		expect(given[0].color).toBe('#e69f00');
		expect(given[1].follows).toBe(true);
	});

	it('does not count a follower among the colors, so the next measurement keeps its own', () => {
		const looks = seriesLooks([{ role: 'measured' }, { role: 'measured', follows: 0 }, { role: 'measured' }]);
		expect(looks[2].colorVar).toBe('--series-measured-2');
	});

	it('ignores a follows that names itself, a later series or another follower', () => {
		// 1 follows 0 properly; 2 names a later series, 3 a follower, 4 itself
		const looks = seriesLooks([
			{ role: 'measured' },
			{ role: 'measured', follows: 0 },
			{ role: 'measured', follows: 3 },
			{ role: 'measured', follows: 1 },
			{ role: 'measured', follows: 4 }
		]);
		expect(looks.map((l) => l.follows)).toEqual([false, true, false, false, false]);
	});
});

describe('limits drawn as lines', () => {
	it('draws alarm lines dashed and abort lines dotted, in their zones’ colors, a lower abort blue', () => {
		// the names each service sends its limits under: the control service's high and low, the
		// analysis service's upper and lower, a channel's name in front on a plot of several
		const looks = seriesLooks([
			{ role: 'measured', name: '101X+' },
			{ role: 'tolerance', name: '101X+: Alarm, lower' },
			{ role: 'tolerance', name: '101X+: Alarm, upper' },
			{ role: 'abort', name: '101X+: Abort, lower' },
			{ role: 'abort', name: '101X+: Abort, upper' },
			{ role: 'abort', name: 'Abort low' },
			{ role: 'abort', name: 'Abort high' }
		]);
		expect(looks.slice(1).map((l) => l.colorVar)).toEqual([
			'--series-tolerance',
			'--series-tolerance',
			'--series-abort-low',
			'--series-abort',
			'--series-abort-low',
			'--series-abort'
		]);
		expect(looks.slice(1).map((l) => l.style.styleName)).toEqual(['dashed', 'dashed', 'dotted', 'dotted', 'dotted', 'dotted']);
		expect(looks[1].style.dash).not.toEqual(looks[3].style.dash);
	});

	it('takes the limit colors from the zones', async () => {
		const { readFileSync } = await import('node:fs');
		const { ZONE_COLORS } = await import('./runLook');
		const css = readFileSync(new URL('../theme/tokens.css', import.meta.url), 'utf8');
		const all = (name: string) => [...css.matchAll(new RegExp(`${name}:\\s*(#[0-9a-f]{6})`, 'g'))].map((m) => m[1]);
		expect(all('--series-tolerance')).toEqual([ZONE_COLORS.warning, ZONE_COLORS.warning, ZONE_COLORS.warning]);
		expect(all('--series-abort')).toEqual([ZONE_COLORS.over, ZONE_COLORS.over, ZONE_COLORS.over]);
		expect(all('--series-abort-low')).toEqual([ZONE_COLORS.under, ZONE_COLORS.under, ZONE_COLORS.under]);
	});
});

describe('the order curves are drawn in', () => {
	it('draws a dashed reference over the measurement, which would hide it', () => {
		const [measured, floor] = seriesLooks([{ role: 'measured' }, { role: 'reference' }]);
		expect(floor.style.z).toBeGreaterThan(measured.style.z);
	});
});

describe('many measured curves', () => {
	it('gives each its own color along viridis once the blue family runs out', () => {
		const series = Array.from({ length: 5 }, () => ({ role: 'measured' as const }));
		const looks = seriesLooks(series);
		const colors = looks.map((l) => l.color);
		expect(new Set(colors).size).toBe(5);
		// the first is the map's first color on the theme shown: the dark theme leaves its dark end out
		expect(colors[0]).toBe('rgb(65 68 135)');
		theme.resolved = 'light';
		expect(seriesLooks(series)[0].color).toBe('rgb(68 1 84)');
		theme.resolved = 'dark';
	});

	it('keeps the blue family for three or fewer, and a follower takes its measurement\'s color', () => {
		expect(seriesLooks([{ role: 'measured' }, { role: 'measured' }]).every((l) => l.color === undefined)).toBe(true);
		const looks = seriesLooks([
			{ role: 'measured' }, { role: 'measured' }, { role: 'measured' }, { role: 'measured' }, { role: 'measured', follows: 1 }
		]);
		expect(looks[4].follows).toBe(true);
		expect(looks[4].color).toBe(looks[1].color);
		expect(new Set(looks.slice(0, 4).map((l) => l.color)).size).toBe(4);
	});

	it('draws a curve in the pattern the service gives it, and says it in the legend', () => {
		const looks = seriesLooks([{ role: 'measured', dash: [], dash_name: 'solid' }, { role: 'measured', dash: [1.5, 3], dash_name: 'dotted' }, { role: 'measured' }]);
		expect(looks.map((l) => l.style.dash)).toEqual([[], [1.5, 3], []]);
		expect(looks.map((l) => l.style.styleName)).toEqual(['solid', 'dotted', 'solid']);
	});

	it('draws a curve in the color the service sends, solid as its role is, and listed', () => {
		const looks = seriesLooks([{ role: 'measured', color: '#2a788e' }, { role: 'measured', color: '#7ad151' }]);
		expect(looks.map((l) => l.color)).toEqual(['#2a788e', '#7ad151']);
		expect(looks.map((l) => l.style.dash)).toEqual([[], []]);
		expect(looks.some((l) => l.follows)).toBe(false);
	});

	it('draws a curve of a role this shell does not know as any other curve', () => {
		const [look] = seriesLooks([{ name: 'Tracked', role: 'result' as never }]);
		expect([look.colorVar, look.style.styleName]).toEqual([ROLE_STYLES.other.colorVar, 'solid']);
		// and the legend never prints the role itself, which is code
		expect(['result', 'other', 'limit'].map((role) => roleWords(role as never))).toEqual(['line', 'line', 'limit line']);
	});
});
