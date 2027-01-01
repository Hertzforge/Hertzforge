/**
 * The MIMO TWR run's screen (PROTOCOL.md, "MIMO TWR Display"): every quantity the service draws
 * offered as a plot type, and the page kinds a screen opens with, on the frame the pulse page layer
 * shares (`../pulse/pulseScreen`).
 *
 * The pages until the operator changes them: Controls (each control's measured record over its
 * reference with the envelope's bands), Errors (the error grid of controls by plays, and the
 * convergence plot), Drives (each drive as played, with the drives against their ceilings), Limits
 * (each limit channel against its bounds), Readings (the sortable table of each play's readings,
 * and the run's numbers), Gains (the identified gain and phase, on a page of their own: two plots a
 * control), Identification (the coherence and the conditioning over the prediction, whose table takes the width) and Law (the law's reported values).
 */

import type { MimoTwrQuantity } from '$lib/protocol/mimoTwr';
import type { PlotType } from '../plots/types';
import type { PulsePageSet } from '../pulse/pulseLayout';
import { pulsePlotTypes, type PulseScreenSpec } from '../pulse/pulseScreen';
import type { PlotPanel } from '../screen/screen.svelte';

export type MtwrPageKind = 'controls' | 'errors' | 'drives' | 'limits' | 'readings' | 'gains' | 'identification' | 'law';

export const MTWR_PAGE_KINDS: MtwrPageKind[] = ['controls', 'errors', 'drives', 'limits', 'readings', 'gains', 'identification', 'law'];

export const MTWR_PAGE_WORDS: Record<MtwrPageKind, string> = {
	controls: 'Controls',
	errors: 'Errors',
	drives: 'Drives',
	limits: 'Limits',
	readings: 'Readings',
	gains: 'Gains',
	identification: 'Identification',
	law: 'Law'
};

export const MTWR_PAGE_QUANTITIES: Record<MtwrPageKind, MimoTwrQuantity[]> = {
	controls: ['envelope'],
	errors: ['error_by_play'],
	drives: ['drive'],
	limits: ['limit'],
	readings: ['readings'],
	gains: ['frf'],
	identification: ['coherence', 'condition', 'prediction'],
	law: ['law', 'readings']
};

export const MTWR_TIME_QUANTITIES: readonly MimoTwrQuantity[] = ['reference', 'response', 'error', 'envelope', 'drive', 'limit', 'scope'];
/** The quantities drawn per channel: a plot may pick one channel. */
export const MTWR_CHANNEL_QUANTITIES: readonly MimoTwrQuantity[] = ['reference', 'response', 'control_error', 'error', 'envelope', 'drive', 'limit', 'frf', 'coherence', 'scope'];

export const MTWR_PAGES: PulsePageSet<MtwrPageKind, MimoTwrQuantity> = {
	testType: 'mimo_twr',
	split: ['controls'],
	former: [
		{ name: 'Identification', quantities: ['frf', 'coherence', 'condition', 'prediction'], now: ['gains', 'identification'] },
		{ name: 'Controls', quantities: ['envelope'], now: ['controls'], with: 'Identification' }
	],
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
		['envelope', { words: 'Envelope', help: "Each control's measured record over its reference at the level played, with the envelope's alarm and abort bands.", group: 'time', families: ['measured', 'reference', 'tolerance', 'abort'], allWords: 'every control' }],
		['response', { words: 'Response', help: "A control's or a monitor's measured record over its reference.", group: 'time', families: ['measured', 'reference'], allWords: 'every control' }],
		['control_error', { words: 'Control Error', help: "How far each control was from its target on the last play, in dB by third-octave band, about a flat line at 0. The four controls furthest out, or the one picked.", group: 'frequency', families: ['measured', 'reference'], allWords: 'the controls furthest out' }],
		['reference', { words: 'Reference', help: "A control's or a monitor's reference at the level played.", group: 'time', families: ['reference'], allWords: 'every control' }],
		['error', { words: 'Error', help: 'The last play\'s response less its reference.', group: 'time', families: ['measured'], allWords: 'every control' }],
		['error_by_play', { words: 'Convergence', help: "Each control's rms error against the play, with the gate.", group: 'numbers', families: ['measured', 'tolerance'] }],
		['drive', { words: 'Drive', help: 'Each drive as played, in volts.', group: 'time', families: ['drive'], allWords: 'every drive' }],
		['limit', { words: 'Limit', help: 'Each limit channel as measured, with its bounds.', group: 'time', families: ['measured', 'limit'], allWords: 'every limit channel' }],
		['frf', { words: 'Identification', help: 'The identified gain and phase from every drive to a channel.', group: 'frequency', families: ['measured'], allWords: 'every control' }],
		['coherence', { words: 'Coherence', help: "A channel's multiple coherence, with the floor.", group: 'frequency', families: ['measured', 'tolerance'], allWords: 'every control' }],
		['condition', { words: 'Conditioning', help: 'The condition number of the identification by line, in the band.', group: 'frequency', families: ['measured'] }],
		['prediction', { words: 'Prediction', help: "Each control's unreachable part against its gate, and each drive's predicted peak and rms against its ceiling.", group: 'numbers' }],
		['law', { words: 'Law Values', help: "The control law's named values on its last call.", group: 'numbers' }],
		['readings', { words: 'Readings', help: 'The run in numbers.', group: 'numbers' }],
		['plays', { words: 'Play Rows', help: 'Every play, in a table.', group: 'numbers' }],
		['scope', { words: 'Scope', help: 'A control during the play in flight.', group: 'time', families: ['measured'], allWords: 'every control' }]
	],
	cards: ['run', 'level', 'errors', 'drives', 'limits', 'table'],
	pageCards: { errors: ['errors'], drives: ['drives'], limits: ['limits'], readings: ['table'] },
	selectors: ['all']
};

export const MTWR_PLOT_TYPES: PlotType[] = pulsePlotTypes(MTWR_SCREEN);

/** The run's channels by kind, by channel table id: what a plot on every channel is drawn for. */
export interface MtwrChannels {
	controls: string[];
	drives: string[];
	limits: string[];
}

/** The kind of channel each per-channel quantity is drawn for; the control error draws its controls in one view. */
const CHANNEL_KIND: Record<string, keyof MtwrChannels> = {
	reference: 'controls',
	response: 'controls',
	error: 'controls',
	envelope: 'controls',
	scope: 'controls',
	frf: 'controls',
	coherence: 'controls',
	drive: 'drives',
	limit: 'limits'
};

/** The most plots one subscription holds (the service's limit). */
export const MAX_SUBSCRIBED = 64;

/** The id a plot on every channel is sent under for one of them. */
export const channelPlotId = (id: string, channel: string) => `${id}@${channel}`;

/**
 * What a window sends for the plots it shows, or the default subscription when it shows none. A
 * per-channel plot that picked channels asks for the first one it picked, by its channel table id.
 * The service draws one channel per plot, so a per-channel plot left on every channel is sent once
 * for each channel of its kind, under `channelPlotId` (the loopback bench, 2026-12-13: a 4 by 4
 * run's Controls page, titled "all inputs", drew control 1 only). Before the run's channels are
 * known, or past the service's plot limit, it is sent once and the service draws the first. A
 * time history carries its point count.
 */
export function mtwrSubscription(plots: PlotPanel[], rate: number, channels: MtwrChannels | null = null): Record<string, unknown> {
	if (!plots.length) return { default: true };
	const sent = mtwrPlots(plots, channels);
	return { rate_hz: rate, plots: sent.length > MAX_SUBSCRIBED ? mtwrPlots(plots, null) : sent };
}

function mtwrPlots(plots: PlotPanel[], channels: MtwrChannels | null): Record<string, unknown>[] {
	return plots.flatMap((p) => {
		const out: Record<string, unknown> = { id: p.id, quantity: p.plot.quantity };
		const c = p.plot.channels;
		const perChannel = (MTWR_CHANNEL_QUANTITIES as readonly string[]).includes(p.plot.quantity);
		if ((MTWR_TIME_QUANTITIES as readonly string[]).includes(p.plot.quantity)) out.points = p.plot.points;
		if (perChannel && Array.isArray(c) && c.length) return [{ ...out, channel: String(c[0]) }];
		const kind = CHANNEL_KIND[p.plot.quantity];
		const every = perChannel && kind && channels ? channels[kind] : [];
		return every.length ? every.map((ch) => ({ ...out, id: channelPlotId(p.id, ch), channel: ch })) : [out];
	});
}
