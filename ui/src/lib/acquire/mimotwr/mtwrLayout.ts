/**
 * The MIMO TWR run's screen (PROTOCOL.md, "MIMO TWR Display"): every quantity the service draws
 * offered as a plot type, and the page kinds a screen opens with, on the frame the pulse page layer
 * shares (`../pulse/pulseScreen`).
 *
 * The pages until the operator changes them: Controls (each control's measured record over its
 * reference with the envelope's bands), Errors (the error grid of controls by plays, and the
 * convergence plot), Drives (each drive as played, with the drives against their ceilings), Limits
 * (each limit channel against its bounds), Readings (the sortable table of each play's readings,
 * and the run's numbers), Identification (the identified gains, the coherence, the conditioning and
 * the prediction) and Law (the law's reported values).
 */

import type { MimoTwrQuantity } from '$lib/protocol/mimoTwr';
import type { PlotType } from '../plots/types';
import type { PulsePageSet } from '../pulse/pulseLayout';
import { pulsePlotTypes, type PulseScreenSpec } from '../pulse/pulseScreen';
import type { PlotPanel } from '../screen/screen.svelte';

export type MtwrPageKind = 'controls' | 'errors' | 'drives' | 'limits' | 'readings' | 'identification' | 'law';

export const MTWR_PAGE_KINDS: MtwrPageKind[] = ['controls', 'errors', 'drives', 'limits', 'readings', 'identification', 'law'];

export const MTWR_PAGE_WORDS: Record<MtwrPageKind, string> = {
	controls: 'Controls',
	errors: 'Errors',
	drives: 'Drives',
	limits: 'Limits',
	readings: 'Readings',
	identification: 'Identification',
	law: 'Law'
};

export const MTWR_PAGE_QUANTITIES: Record<MtwrPageKind, MimoTwrQuantity[]> = {
	controls: ['envelope'],
	errors: ['error_by_play'],
	drives: ['drive'],
	limits: ['limit'],
	readings: ['readings'],
	identification: ['frf', 'coherence', 'condition', 'prediction'],
	law: ['law', 'readings']
};

export const MTWR_TIME_QUANTITIES: readonly MimoTwrQuantity[] = ['reference', 'response', 'error', 'envelope', 'drive', 'limit', 'scope'];
/** The quantities drawn per channel: a plot may pick one channel. */
export const MTWR_CHANNEL_QUANTITIES: readonly MimoTwrQuantity[] = ['reference', 'response', 'error', 'envelope', 'drive', 'limit', 'frf', 'coherence', 'scope'];

export const MTWR_PAGES: PulsePageSet<MtwrPageKind, MimoTwrQuantity> = {
	testType: 'mimo_twr',
	kinds: MTWR_PAGE_KINDS,
	words: MTWR_PAGE_WORDS,
	quantities: MTWR_PAGE_QUANTITIES,
	timeQuantities: MTWR_TIME_QUANTITIES,
	channelQuantities: MTWR_CHANNEL_QUANTITIES,
	rates: [1, 2, 5],
	defaultRate: 2,
	maxPages: 12
};

/** MIMO TWR's screen: its plot types, its cards, and the cards its pages hold. */
export const MTWR_SCREEN: PulseScreenSpec<MtwrPageKind, MimoTwrQuantity> = {
	pages: MTWR_PAGES,
	plots: [
		['envelope', { words: 'Envelope', help: "Each control's measured record over its reference at the rung played, with the envelope's alarm and abort bands.", group: 'time', families: ['measured', 'reference', 'tolerance', 'abort'] }],
		['response', { words: 'Response', help: "A control's or a monitor's measured record over its reference.", group: 'time', families: ['measured', 'reference'] }],
		['reference', { words: 'Reference', help: "A control's or a monitor's reference at the rung.", group: 'time', families: ['reference'] }],
		['error', { words: 'Error', help: 'The last play\'s response less its reference.', group: 'time', families: ['measured'] }],
		['error_by_play', { words: 'Convergence', help: "Each control's rms error against the play, with the gate.", group: 'numbers', families: ['measured', 'tolerance'] }],
		['drive', { words: 'Drive', help: 'Each drive as played, in volts.', group: 'time', families: ['drive'] }],
		['limit', { words: 'Limit', help: 'Each limit channel as measured, with its bounds.', group: 'time', families: ['measured', 'limit'] }],
		['frf', { words: 'Identification', help: 'The identified gain and phase from every drive to a channel.', group: 'frequency', families: ['measured'] }],
		['coherence', { words: 'Coherence', help: "A channel's multiple coherence, with the floor.", group: 'frequency', families: ['measured', 'tolerance'] }],
		['condition', { words: 'Conditioning', help: 'The condition number of the identification by line, in the band.', group: 'frequency', families: ['measured'] }],
		['prediction', { words: 'Prediction', help: "Each control's unreachable part against its gate, and each drive's predicted peak and rms against its ceiling.", group: 'numbers' }],
		['law', { words: 'Law Values', help: "The control law's named values on its last call.", group: 'numbers' }],
		['readings', { words: 'Readings', help: 'The run in numbers.', group: 'numbers' }],
		['plays', { words: 'Play Rows', help: 'Every play, in a table.', group: 'numbers' }],
		['scope', { words: 'Scope', help: 'A control during the play in flight.', group: 'time', families: ['measured'] }]
	],
	cards: ['run', 'level', 'errors', 'drives', 'limits', 'table'],
	pageCards: { errors: ['errors'], drives: ['drives'], limits: ['limits'], readings: ['table'] },
	selectors: ['all']
};

export const MTWR_PLOT_TYPES: PlotType[] = pulsePlotTypes(MTWR_SCREEN);

/**
 * What a window sends for the plots it shows, or the default subscription when it shows none. A
 * per-channel plot that picked channels asks for the first one it picked, by its channel table id
 * (the service draws one channel or every one), and a time history its point count.
 */
export function mtwrSubscription(plots: PlotPanel[], rate: number): Record<string, unknown> {
	if (!plots.length) return { default: true };
	return {
		rate_hz: rate,
		plots: plots.map((p) => {
			const out: Record<string, unknown> = { id: p.id, quantity: p.plot.quantity };
			const c = p.plot.channels;
			if ((MTWR_CHANNEL_QUANTITIES as readonly string[]).includes(p.plot.quantity) && Array.isArray(c) && c.length) out.channel = String(c[0]);
			if ((MTWR_TIME_QUANTITIES as readonly string[]).includes(p.plot.quantity)) out.points = p.plot.points;
			return out;
		})
	};
}
