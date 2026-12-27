/** A MIMO TWR layout kept before the Gains page, opened on the pages of today. */
import { describe, expect, it } from 'vitest';
import { fromSaved, toSaved } from '../screen/layout';
import { defaultPulseScreen, pulseHooks, pulseScreenLayout, type PulseScreenSpec } from '../pulse/pulseScreen';
import type { ScreenLayout } from '../screen/types';
import { MTWR_PAGES, MTWR_PLOT_TYPES, MTWR_SCREEN, type MtwrPageKind } from './mtwrLayout';
import type { MimoTwrQuantity } from '$lib/protocol/mimoTwr';

const BEFORE: MtwrPageKind[] = ['controls', 'errors', 'drives', 'limits', 'readings', 'identification', 'law'];
const before: PulseScreenSpec<MtwrPageKind, MimoTwrQuantity> = {
	...MTWR_SCREEN,
	pages: { ...MTWR_PAGES, split: [], quantities: { ...MTWR_PAGES.quantities, identification: ['frf', 'coherence', 'condition', 'prediction'] } }
};
const hooks = pulseHooks(MTWR_SCREEN, { method: 'x', topic: 'y' });
const offer = { types: hooks.types, cards: hooks.cards };
const old = () => pulseScreenLayout(before, MTWR_PLOT_TYPES, BEFORE.map((kind) => ({ name: MTWR_PAGES.words[kind], kind })), 2, 1.7);
const opened = (l: ScreenLayout) => hooks.renew!(fromSaved(toSaved(l), offer)!, 1.7);
const shape = (l: ScreenLayout) => l.pages.map((p) => [p.name, p.panels.map((x) => (x.kind === 'plot' ? [x.plot.quantity, x.plot.display.lanes] : x.card))]);

describe('a layout kept before the Gains page', () => {
	it('opens on the pages a new screen opens with, each id once', () => {
		const l = opened(old());
		expect(shape(l)).toEqual(shape(defaultPulseScreen(MTWR_SCREEN, MTWR_PLOT_TYPES, 1.7)));
		const ids = l.pages.flatMap((p) => [p.id, ...p.panels.map((x) => x.id)]);
		expect(new Set(ids).size).toBe(ids.length);
		// and once renewed, it is left alone
		expect(opened(l)).toEqual(l);
	});

	it('keeps a page the operator changed, and pages of their own', () => {
		const l = old();
		const ident = l.pages[5].panels[0];
		if (ident.kind === 'plot') ident.plot.title = 'My Gains';
		expect(shape(opened(l))).toEqual(shape(l));
	});

	it('leaves the Controls page of a layout of today as the operator set it', () => {
		const l = defaultPulseScreen(MTWR_SCREEN, MTWR_PLOT_TYPES, 1.7);
		const p = l.pages[0].panels[0];
		if (p.kind === 'plot') p.plot.display.lanes = 'overlay';
		expect(shape(opened(l))).toEqual(shape(l));
	});
});
