/**
 * Specify in a narrow window: what its styles come to at 1100 px, read from the rules themselves
 * in the order they apply. Nothing a person reads there may be cut, covered or left without room.
 */
import { readFileSync } from 'node:fs';
import { parse } from 'svelte/compiler';
import { describe, expect, it } from 'vitest';

type Node = { type: string; start: number; end: number; name?: string; prelude?: string | Node; property?: string; value?: string; children?: Node[]; block?: { children: Node[] } | null };

/** What every rule of exactly `selector` declares at `width`, the later over the earlier. */
function styles(file: string, width: number) {
	const source = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8');
	const rules: { selectors: string[]; block: Node[] }[] = [];
	const walk = (nodes: Node[]) => {
		for (const node of nodes) {
			if (node.type === 'Atrule' && node.name === 'media') {
				const [most, least] = ['max', 'min'].map((end) => String(node.prelude).match(new RegExp(`${end}-width:\\s*(\\d+)px`))?.[1]);
				if ((most || least) && width <= Number(most ?? Infinity) && width >= Number(least ?? 0)) walk(node.block!.children);
			} else if (node.type === 'Rule') {
				const { start, end } = node.prelude as Node;
				rules.push({ selectors: source.slice(start, end).split(',').map((each) => each.trim()), block: node.block!.children });
			}
		}
	};
	walk((parse(source, { modern: true }).css as unknown as { children: Node[] }).children);
	const of = (selector: string): Record<string, string> =>
		Object.fromEntries(rules.filter((rule) => rule.selectors.includes(selector)).flatMap((rule) => rule.block.filter((each) => each.type === 'Declaration').map((each) => [each.property!, each.value!])));
	/** The selectors that cut a text short with an ellipsis. */
	const cuts = () => rules.flatMap((rule) => rule.selectors).filter((selector) => of(selector)['text-overflow'] === 'ellipsis');
	return { of, cuts };
}

describe('Specify at 1100 px', () => {
	const specify = styles('workspaces/Specify.svelte', 1100);

	it('leaves the results as much as both side columns are given up for', () => {
		const columns = specify.of('.specify')['grid-template-columns'];
		expect(columns).toMatch(/minmax\(0, 1fr\)$/);
		const sides = [...columns.matchAll(/(\d+)px/g)].reduce((sum, [, px]) => sum + Number(px), 0);
		// the rail takes 84
		expect(1100 - 84 - sides).toBeGreaterThanOrEqual(480);
		expect(styles('workspaces/Specify.svelte', 1600).of('.specify')['grid-template-columns']).not.toBe(columns);
	});

	it('cuts no text of its own with an ellipsis', () => {
		expect(specify.cuts()).toEqual([]);
	});

	it('wraps every cell of the record, a long name included', () => {
		expect(specify.of('td')['overflow-wrap']).toBe('break-word');
		expect(specify.of('td .link')).toMatchObject({ display: 'inline', 'white-space': 'normal' });
		// who chose a step is a cell that wraps, not one of the cells kept on a line
		const source = readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8');
		expect(source).toMatch(/<td class="by">\{#each choosers\(step\)/);
		expect(specify.of('.by')['white-space']).toBeUndefined();
	});

	it('stacks what each event will issue, every cell under its own heading', () => {
		expect(specify.of('.plan tr').display).toBe('block');
		expect(specify.of('.plan td')).toMatchObject({ display: 'grid', 'grid-template-columns': '96px minmax(0, 1fr)' });
		expect(specify.of('.plan td::before').content).toBe('attr(data-label)');
		expect(styles('workspaces/Specify.svelte', 1600).of('.plan td').display).toBeUndefined();
		const source = readFileSync(new URL('./Specify.svelte', import.meta.url), 'utf8');
		const plan = source.slice(source.indexOf('<table class="plan">'), source.indexOf('</table>', source.indexOf('<table class="plan">')));
		const heads = [...plan.matchAll(/<th>([^<]+)<\/th>/g)].map((m) => m[1]);
		expect(heads.length).toBe(6);
		expect([...plan.matchAll(/<td[^>]* data-label="([^"]+)"/g)].map((m) => m[1])).toEqual(heads);
	});

	it('keeps a source\'s name nearer its own box than the next one\'s, where it goes to a line below', () => {
		expect(parseInt(specify.of('.reads').gap)).toBeGreaterThanOrEqual(3 * parseInt(specify.of('.reads label').gap));
	});

	it('gives a plot its height beside the lines its title and legend take', () => {
		expect(specify.of('.view.curves')).toMatchObject({ height: 'auto', 'min-height': '380px' });
		const pane = styles('viz/SpectrumPane.svelte', 1100);
		expect(pane.of('.named .title')).toMatchObject({ overflow: 'visible', 'white-space': 'normal' });
		expect({ ...pane.of('.legend'), ...pane.of('.named .legend') }).toMatchObject({ 'flex-wrap': 'wrap', overflow: 'visible', 'max-height': 'none' });
		// it grows, and does not give its height up to the lines around it
		expect(pane.of('.named .plot').flex).toBe('1 0 auto');
	});

	it('shows the product name whole beside the search box', () => {
		expect(styles('shell/TopBar.svelte', 1200).of('.brand')['min-width']).toBe('170px');
		const bar = styles('shell/TopBar.svelte', 1100);
		expect(bar.of('.ws').display).toBe('none');
		// the name is off the bar there, and holds no room the search could have
		expect(parseInt(bar.of('.brand')['min-width'])).toBeLessThanOrEqual(60);
		expect(styles('shell/TopBar.svelte', 1600).of('.ws').display).not.toBe('none');
	});
});

describe('a low or narrow window', () => {
	it('leaves the form its room whatever stands over the buttons', () => {
		const specify = styles('workspaces/Specify.svelte', 1366);
		expect(specify.of('.derivation > .scroll')['flex']).toMatch(/^1 0 /);
		expect(specify.of('.understood')['flex']).toMatch(/^0 1 /);
	});

	it('keeps a cursor value and its unit on one line, and shows the whole count of what an object holds', () => {
		expect(styles('viz/SpectrumPane.svelte', 1366).of('.val')['white-space']).toBe('nowrap');
		const holds = styles('project/ProjectTree.svelte', 1366).of('.holds');
		expect([holds['text-overflow'], holds['overflow'], holds['white-space']]).toEqual([undefined, undefined, 'normal']);
	});
});

describe('the top bar from 1024 px up', () => {
	it('lets the search give way before the file buttons are drawn over it, and a connection that is up its word', () => {
		for (const width of [1024, 1100, 1250, 1440]) {
			const bar = styles('shell/TopBar.svelte', width);
			const [, shrink] = bar.of('.trigger').flex.split(' ').map(Number);
			// far ahead of the right side, whose buttons do not shrink and would run out of its box
			expect(shrink, `${width}`).toBeGreaterThanOrEqual(1000);
			expect(bar.of('.trigger')['min-width'], `${width}`).toBe('36px');
			expect(bar.of('.right :global(.pill.open .word)').display, `${width}`).toBe(width > 1350 ? undefined : 'none');
		}
	});
});

describe('a legend under a plot', () => {
	it('is never squeezed under its cap, which shows four rows, and has a bar in sight where it scrolls', () => {
		const legend = styles('viz/SpectrumPane.svelte', 1440).of('.legend');
		expect(legend.flex).toBe('none');
		// a row is 18 px and the root 14 px
		expect(Number(/, ([\d.]+)rem\)$/.exec(legend['max-height'])?.[1]) * 14).toBeGreaterThanOrEqual(4 * 18);
		expect(legend).toMatchObject({ 'overflow-y': 'auto', 'scrollbar-width': 'auto', 'scrollbar-color': 'auto' });
	});
});

describe('the top bar at 1000 px', () => {
	it('keeps the theme button in the window with a project unsaved', () => {
		const px = (value?: string) => Number(/^(\d+)px$/.exec(value ?? '')?.[1] ?? Infinity);
		const small = styles('shell/TopBar.svelte', 1000);
		expect(px(small.of('.who')['max-width'])).toBeLessThanOrEqual(64);
		expect(px(small.of('.right').gap)).toBeLessThanOrEqual(4);
		// the units are told apart by the end of their words: they are not what gives way
		expect(px(small.of('.units')['max-width'])).toBe(190);
		const [pill, wide] = [1000, 1366].map((width) => styles('shell/ConnectionPill.svelte', width));
		expect(pill.of('.open .word').display).toBe('none');
		expect(wide.of('.open .word').display).toBeUndefined();
		// only a service that answers drops its word
		expect(pill.of('.word').display).toBeUndefined();
	});
});
