/**
 * What the station still lacks for a MIMO TWR run, all of it at once: the service refuses an arm for
 * one reason at a time, and an operator should not have to press Start to learn the next. The
 * checks are the service's own (`mimo_twr.arm`), read from what it states of its simulator.
 */
import type { MimoTwrStartWait } from '$lib/protocol/mimoTwr';
import type { ChannelRow, SimModel, StationSelected } from '$lib/protocol/types';
import { formatNumber } from '$lib/viz/format';

/** A structure as the service lists it; a later service states the rate it plays at. */
type Structure = SimModel & { rate_hz?: number };

/** The seat a run is to start on: the simulator's structures, the table's size, the reference's rate, and whether a specification seeded it. */
export interface TwrSeat {
	structures: readonly Structure[];
	inputs: number;
	drives: number;
	fsHz: number;
	seeded: boolean;
}

const CHOOSE = 'Choose the simulated structure MIMO TWR is played on, under Configure.';

/** Where the run's rate is changed: it is the reference's own, so a seeded one is made again in Specify. */
function rateHow(rateHz: number, seeded: boolean): string {
	const at = formatNumber(rateHz, 6);
	return seeded
		? `The rate is the reference's own and is not changed here: in Specify, make the waveforms with Replication Reference at a sample rate of ${at} Hz, issue that as a new revision, and seed this setup from it again.`
		: `The rate is the reference's own: take a reference at ${at} Hz under Reference & Conditioning.`;
}

/** With no structure chosen: what to choose, by the table's size, and at once the rate those play at where the reference is at another. Null where none is the table's size. */
function notChosen(seat: TwrSeat, words: Record<string, string>): { fits: string[]; rate: string | null } | null {
	const sized = seat.structures.filter((s) => s.inputs === seat.inputs && s.drives === seat.drives);
	if (!sized.length) return null;
	const off = sized.map((s) => s.rate_hz).filter((r): r is number => r !== undefined);
	const wrong = off.length === sized.length && Number.isFinite(seat.fsHz) && off.every((r) => Math.abs(r - seat.fsHz) > 1e-9);
	const at = [...new Set(off)];
	return {
		fits: sized.map((s) => `"${words[s.name] ?? s.name}"`),
		rate: wrong ? `The structures of this size play at ${at.map((r) => formatNumber(r, 6)).join(' or ')} Hz only, and the reference is at ${formatNumber(seat.fsHz, 6)} Hz. ${rateHow(at[0], seat.seeded)}` : null
	};
}

/** The service's own list of what holds Start, each with what to do about it; a structure by the name Configure gives it. */
export function servedWaits(waits: readonly MimoTwrStartWait[], words: Record<string, string> = {}, seat: TwrSeat | null = null): string[] {
	const named = (text: string) => Object.entries(words).reduce((said, [name, called]) => said.replace(new RegExp(`"?(?<![\\w-])${name}(?![\\w-])"?`, 'g'), `"${called}"`), text);
	return waits.flatMap((w) => {
		if (w.reason === 'structure_not_chosen') {
			const sized = seat ? notChosen(seat, words) : null;
			if (!sized) return [`${named(w.message)} The structure is chosen under Configure.`];
			return [`${CHOOSE} This table fits ${sized.fits.join(', ')}.`, ...(sized.rate ? [sized.rate] : [])];
		}
		if (w.reason !== 'arm_refused') return [named(w.message)];
		const rate = /plays at ([\d.]+) Hz/.exec(w.message);
		return [`${named(w.message)} ${rate ? rateHow(Number(rate[1]), seat?.seeded ?? false) : 'Choose another structure under Configure, or change the setup to fit this one.'}`];
	});
}

/** The inputs a structure's responses go to and the drives, as the table has them enabled. */
export function seatSize(rows: readonly ChannelRow[]): { inputs: number; drives: number } {
	const on = rows.filter((r) => r.enabled);
	return { inputs: on.filter((r) => r.role === 'control' || r.role === 'monitor').length, drives: on.filter((r) => r.role === 'drive').length };
}

export function stationWaits(selected: StationSelected | null, structures: readonly Structure[], rows: readonly ChannelRow[], fsHz: number, words: Record<string, string> = {}, seeded = false): string[] {
	if (selected?.kind !== 'sim') return [];
	if (selected.simulator?.plant) return ['The simulator holds a model from a file, which MIMO TWR does not play: choose one of its structures under Configure.'];
	const name = selected.simulator?.twr_structure ?? null;
	const { inputs, drives } = seatSize(rows);
	if (!name) {
		const rate = notChosen({ structures, inputs, drives, fsHz, seeded }, words)?.rate;
		return rate ? [CHOOSE, rate] : [CHOOSE];
	}
	const held = structures.find((s) => s.name === name);
	if (!held) return [];
	const called = words[name] ?? name;
	const out: string[] = [];
	if (inputs !== held.inputs || drives !== held.drives) out.push(`The simulated structure "${called}" has ${held.inputs} responses and ${held.drives} drives, and the channel table has ${inputs} enabled inputs and ${drives} drives: enable that many rows, or choose another structure under Configure.`);
	if (held.rate_hz !== undefined && Number.isFinite(fsHz) && Math.abs(held.rate_hz - fsHz) > 1e-9) out.push(`The simulated structure "${called}" plays at ${formatNumber(held.rate_hz, 6)} Hz, and the reference is at ${formatNumber(fsHz, 6)} Hz. ${rateHow(held.rate_hz, seeded)}`);
	return out;
}
