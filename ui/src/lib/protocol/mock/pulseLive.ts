/** What the two shock mocks draw alike while their station plays, and the review of an identification. */

import type { ChannelRow, ChannelSelector, IdentificationReview, View } from '../types';
import { spectrogram, timeWindow } from './history';

const round = (v: number, d = 4) => Math.round(v * 10 ** d) / 10 ** d;

/** The enabled inputs a plot's `channels` names; `limited` are the channels with a limit. */
export function pickInputs(rows: ChannelRow[], of: ChannelSelector | undefined, limited: number[]): ChannelRow[] {
	const inputs = rows.filter((x) => x.enabled && x.role !== 'drive');
	if (Array.isArray(of)) return inputs.filter((x) => of.includes(x.index));
	if (of === 'control') return inputs.filter((x) => x.role === 'control');
	if (of === 'limited') return inputs.filter((x) => limited.includes(x.index));
	return inputs;
}

/** The `time` or `spectrogram` views of `inputs`, at `peak` in the channel's unit now. */
export function liveViews(run: object, kind: 'time' | 'spectrogram', inputs: ChannelRow[], now: number, peak: number, plot: { points?: number; window_s?: number }, band: [number, number]): View[] {
	return inputs.map((x) => {
		const s = { title: `Channel ${x.index}: ${x.description || x.role}`, unit: x.units, now, fs: 20480 };
		if (kind === 'time') return timeWindow({ ...s, name: `Channel ${x.index}` }, plot.window_s ?? 1, plot.points ?? 1024, () => peak * (Math.random() - 0.5), () => peak * (0.3 + 0.3 * Math.random()));
		const density = (peak / 4) ** 2 / (band[1] - band[0]);
		return spectrogram(run, s, plot.window_s ?? 30, band, true, (lo, hi) => (hi >= band[0] && lo <= band[1] ? density : density * 1e-5) * (0.5 + Math.random()));
	});
}

/** The review: every channel heard, each limit active where the pulse would pass it. */
export function pulseReview(rows: ChannelRow[], at: { level_db: number; peak: number; vpk: number; ceiling: number }, limits: Map<number, number>): IdentificationReview {
	const inputs = pickInputs(rows, 'all', []);
	const held = Math.min(1, ...[...limits.values()].map((c) => c / at.peak));
	const list: IdentificationReview['rows'] = inputs.map((x) => {
		const limit = limits.get(x.index);
		const control = x.role === 'control';
		const cut = limit === undefined ? 0 : Math.max(0, 20 * Math.log10(at.peak / limit));
		const words = cut > 0 ? `Limit will be active: it holds the drive down, by up to ${cut.toFixed(1)} dB` : `Limit will not be active: ${(20 * Math.log10((limit ?? 1) / (at.peak * held))).toFixed(1)} dB under it at the nearest`;
		return {
			channel: x.index,
			description: x.description,
			control,
			limited: limit !== undefined,
			unit: x.units,
			snr_db: 30,
			rms: null,
			peak: round(at.peak * held),
			mark: cut > 0 ? 'limiting' : control || limit !== undefined ? 'ok' : 'plain',
			flags: limit === undefined ? [] : [words]
		};
	});
	return reviewed(at.level_db, { rms_v: round((at.vpk * held) / 5), peak_v: round(at.vpk * held), ceiling_v: at.ceiling, mark: 'plain', flags: [] }, list);
}

/** A review of these rows: how many carry each mark, and the control and limited ones first. */
export function reviewed(level_db: number, drive: IdentificationReview['drive'], list: IdentificationReview['rows']): IdentificationReview {
	const counts: IdentificationReview['counts'] = { dead: 0, abort: 0, alarm: 0, check: 0, limiting: 0, ok: 0, plain: 0 };
	for (const x of list) counts[x.mark] += 1;
	const first = list.filter((x) => x.control || x.limited);
	return {
		level_db,
		summary: counts.limiting ? `${list.length} channel${list.length === 1 ? '' : 's'}: ${counts.limiting} limiting, ${counts.ok + counts.plain} with nothing wrong` : `${list.length} channel${list.length === 1 ? '' : 's'}, nothing wrong`,
		counts,
		drive,
		controls: [...first.filter((x) => x.mark === 'limiting'), ...first.filter((x) => x.mark !== 'limiting')].map((x) => x.channel),
		rows: list,
		basis: 'Predicted from this identification, taking the article to respond in proportion to the drive.'
	};
}
