/**
 * The SRS shock run's screen (PROTOCOL.md, "SRS Shock Display"): every quantity the service draws
 * offered as a plot type, the page kinds a screen opens with, and the pulses picked in the pulse
 * table to lay over the SRS and Pulse plots, on the frame the pulse page layer shares
 * (`../pulse/pulseScreen`).
 *
 * The pages until the operator changes them: SRS (the measured SRS against the target at the level
 * fired, with its alarm and abort bands), Pulse (the measured pulse and the drive played),
 * Kinematics (velocity and displacement), Limit Channels (each limit channel's predicted SRS
 * against its bound, and its gain), Components (the table in force and the law's last gains),
 * Pulses (the pulse table and the run's numbers), Law (the law's reported values) and, apart from
 * them, System ID (`SRS_SYSID`). A kept layout's Identification page stays where the operator
 * changed it.
 */

import type { SrsQuantity } from '$lib/protocol/srs';
import type { PlotType } from '../plots/types';
import type { PulsePageSet } from '../pulse/pulseLayout';
import { historyWindow, SPECTROGRAM_WINDOW } from '../plots/window';
import { pulsePlotTypes, pulseSysid, type PulseScreenSpec } from '../pulse/pulseScreen';

export { MAX_OVERLAY, overlaidViews, toggleOverlay, withOverlay } from '../pulse/pulseLayout';

export type SrsPageKind = 'srs' | 'pulse' | 'kinematics' | 'identification' | 'limit_channels' | 'components' | 'pulses' | 'law';

export const SRS_PAGE_KINDS: SrsPageKind[] = ['srs', 'pulse', 'kinematics', 'identification', 'limit_channels', 'components', 'pulses', 'law'];

export const SRS_PAGE_WORDS: Record<SrsPageKind, string> = {
	srs: 'SRS',
	pulse: 'Pulse',
	kinematics: 'Kinematics',
	identification: 'Identification',
	limit_channels: 'Limit Channels',
	components: 'Components',
	pulses: 'Pulses',
	law: 'Law'
};

export const SRS_RATES = [1, 2, 5];
export const SRS_DEFAULT_RATE = 2;
export const MAX_SRS_PAGES = 12;

/** The quantities each page draws, in order. */
export const SRS_PAGE_QUANTITIES: Record<SrsPageKind, SrsQuantity[]> = {
	srs: ['srs'],
	pulse: ['pulse'],
	kinematics: ['velocity', 'displacement'],
	identification: ['identification'],
	limit_channels: ['limit_channels', 'limit_frf'],
	components: ['components'],
	pulses: ['readings'],
	law: ['law', 'readings']
};

/** The quantities drawn as time histories: the only plots that take a point count. */
export const SRS_TIME_QUANTITIES: readonly SrsQuantity[] = ['pulse', 'velocity', 'displacement', 'time'];

/** Every quantity the service offers, in the order its result lists them. */
export const SRS_QUANTITIES: readonly SrsQuantity[] = ['srs', 'control_error', 'pulse', 'velocity', 'displacement', 'identification', 'frf', 'coherence', 'time', 'spectrogram', 'components', 'limit_channels', 'limit_frf', 'law', 'readings', 'pulses'];

export const SRS_PAGES: PulsePageSet<SrsPageKind, SrsQuantity> = {
	testType: 'srs',
	kinds: SRS_PAGE_KINDS,
	words: SRS_PAGE_WORDS,
	quantities: SRS_PAGE_QUANTITIES,
	timeQuantities: SRS_TIME_QUANTITIES,
	rates: SRS_RATES,
	defaultRate: SRS_DEFAULT_RATE,
	maxPages: MAX_SRS_PAGES,
	defaults: ['srs', 'pulse', 'kinematics', 'limit_channels', 'components', 'pulses', 'law'],
	channelQuantities: ['time', 'spectrogram'],
	// System ID draws it, with the samples it is read from
	former: [{ name: 'Identification', quantities: ['identification'], now: [] }]
};

/** SRS shock's screen: its plot types, cards and first pages; the pulse table on the Pulses page. */
export const SRS_SCREEN: PulseScreenSpec<SrsPageKind, SrsQuantity> = {
	pages: SRS_PAGES,
	plots: [
		['srs', { words: 'SRS', help: "The measured pulse's shock response spectrum against the target at the level fired, with its alarm and abort bands.", group: 'frequency', families: ['measured', 'reference', 'tolerance', 'abort'] }],
		['control_error', { words: 'Control Error', help: 'How far the measured SRS is from the target at each natural frequency, in dB, with the alarm and abort bands about 0. Where a limit is active, that limit is the target.', group: 'frequency', families: ['measured', 'limit', 'reference', 'tolerance', 'abort'] }],
		['pulse', { words: 'Pulse', help: 'The measured pulse, and the drive as played.', group: 'time', families: ['measured', 'drive'] }],
		['velocity', { words: 'Velocity', help: "The measured pulse's velocity.", group: 'time', families: ['measured'] }],
		['displacement', { words: 'Displacement', help: "The measured pulse's displacement.", group: 'time', families: ['measured'] }],
		['identification', { words: 'Identification', help: 'The identified gain to the control channel with its floor, and the coherence with the hold it must reach.', group: 'frequency', families: ['measured', 'tolerance'] }],
		['frf', { words: 'Frequency Response', help: 'The identified gain from the drive to the control, as the identification plays and after it.', group: 'frequency', families: ['measured', 'tolerance'] }],
		['coherence', { words: 'Coherence', help: "The identification's coherence, with the hold it must reach.", group: 'frequency', families: ['measured', 'tolerance'] }],
		['time', { words: 'Time History', help: "Each input's newest samples, as the station plays.", group: 'time', window: historyWindow(), families: ['measured'] }],
		['spectrogram', { words: 'Spectrogram', help: "Each input's spectrum over the last seconds, as a scrolling map, a waterfall or a 3D surface.", group: 'frequency', spectrogram: true, window: SPECTROGRAM_WINDOW }],
		['components', { words: 'Components', help: "Each component's drive amplitude in the table in force, and the gains the control law last returned.", group: 'frequency', families: ['measured', 'drive'] }],
		['limit_channels', { words: 'Limit Channels', help: "Each limit channel's predicted SRS for the last drive against its bound.", group: 'frequency', families: ['measured', 'limit'] }],
		['limit_frf', { words: 'Limit Gains', help: 'The gain from the drive to each limit channel, measured or supplied.', group: 'frequency', families: ['measured'] }],
		['law', { words: 'Law Values', help: "The control law's reported values on its last call.", group: 'numbers' }],
		['readings', { words: 'Readings', help: 'The run in numbers.', group: 'numbers' }]
	],
	cards: ['run', 'level', 'pulses', 'review'],
	pageCards: { pulses: ['pulses'] }
};

export const SRS_PLOT_TYPES: PlotType[] = pulsePlotTypes(SRS_SCREEN);

/** The System ID page: the identification as it plays, and the review of what it found. */
export const SRS_SYSID = pulseSysid(SRS_PLOT_TYPES);
