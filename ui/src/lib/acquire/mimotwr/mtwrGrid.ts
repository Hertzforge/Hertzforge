/**
 * The error grid: controls down, plays across, one cell per control per play with its rms error
 * and its verdict. A cell carries the number and a mark (a check for a pass, an octagon for a
 * miss), so color is never the only sign. Built from the service's play rows only; a control the
 * run did not judge on a play has an empty cell. The grid shows the latest plays when there are
 * more than fit, and each column says its rung.
 */

import type { MimoTwrPlayRow } from '$lib/protocol/mimoTwr';
import { formatNumber } from '$lib/viz/format';

export interface ErrorCell {
	play: number;
	channel: string;
	passed: boolean;
	rms_error_pct: number;
	/** What the cell shows: the error in percent. */
	text: string;
	/** What the cell says on hover and to a screen reader. */
	label: string;
}

export interface ErrorColumn {
	index: number;
	rung: number | null;
	rung_db: number;
	kind: MimoTwrPlayRow['kind'];
	passed: boolean;
	/** The first play of its rung, so the rung is named once over its plays. */
	firstOfRung: boolean;
}

export interface ErrorGrid {
	controls: string[];
	columns: ErrorColumn[];
	/** `cells[c][p]`: control `c` (in `controls`' order) on column `p`, or null. */
	cells: (ErrorCell | null)[][];
	/** Plays left out on the left. */
	hidden: number;
}

export const GRID_COLUMNS = 24;

export function errorGrid(rows: readonly MimoTwrPlayRow[], controls: readonly string[], max = GRID_COLUMNS): ErrorGrid {
	const shown = rows.slice(Math.max(0, rows.length - max));
	const chans = controls.length ? [...controls] : [...new Set(rows.flatMap((r) => r.verdict.controls.map((c) => c.channel)))];
	const cells = chans.map((ch) =>
		shown.map((r): ErrorCell | null => {
			const c = r.verdict.controls.find((x) => x.channel === ch);
			if (!c) return null;
			const text = formatNumber(c.rms_error_pct, 3);
			return {
				play: r.index,
				channel: ch,
				passed: c.passed,
				rms_error_pct: c.rms_error_pct,
				text,
				label: `Control ${ch}, play ${r.index + 1} at ${formatNumber(r.rung_db, 3)} dB: ${c.passed ? 'within its gate' : 'over its gate'}, ${text} % rms error`
			};
		})
	);
	const columns = shown.map((r, i): ErrorColumn => ({ index: r.index, rung: r.rung, rung_db: r.rung_db, kind: r.kind, passed: r.verdict.passed, firstOfRung: i === 0 || shown[i - 1].rung !== r.rung || shown[i - 1].kind !== r.kind }));
	return { controls: chans, columns, cells, hidden: rows.length - shown.length };
}

/** The readings of each play, for the readings table, and how it sorts. */
export interface ReadingRow {
	play: number;
	kind: MimoTwrPlayRow['kind'];
	rung_db: number;
	global_rms_error_pct: number | null;
	opposition_ratio: number;
	max_drive_share_pct: number;
	condition_max: number;
	max_drive_vpk: number;
	/** The unseen drive's share of the whole drive's energy, percent (the drive outside the band alone with as many controls as drives or more); null when not read. */
	unseen_share_pct: number | null;
	/** The unseen drive's largest peak on any drive, percent of that drive's ceiling; null when not read. */
	unseen_peak_pct: number | null;
	limited: boolean;
	passed: boolean;
}

export type ReadingKey = keyof ReadingRow;

export function readingRows(rows: readonly MimoTwrPlayRow[]): ReadingRow[] {
	return rows.map((r) => ({
		play: r.index + 1,
		kind: r.kind,
		rung_db: r.rung_db,
		global_rms_error_pct: r.verdict.global_rms_error_pct,
		opposition_ratio: r.readings.opposition_ratio,
		max_drive_share_pct: r.readings.max_drive_share_pct,
		condition_max: r.readings.condition_max,
		max_drive_vpk: r.drive_vpk.length ? Math.max(...r.drive_vpk) : 0,
		unseen_share_pct: r.unseen_drive?.share_pct ?? null,
		unseen_peak_pct: r.unseen_drive?.peak_pct.length ? Math.max(...r.unseen_drive.peak_pct) : null,
		limited: r.limited,
		passed: r.verdict.passed
	}));
}

export function sortReadings(rows: readonly ReadingRow[], key: ReadingKey, ascending: boolean): ReadingRow[] {
	const out = [...rows];
	out.sort((a, b) => {
		const x = a[key];
		const y = b[key];
		const c = typeof x === 'number' && typeof y === 'number' ? x - y : x === null || y === null ? (x === null ? -1 : 0) - (y === null ? -1 : 0) : String(x).localeCompare(String(y));
		return (ascending ? c : -c) || a.play - b.play;
	});
	return out;
}

/** One channel against its bound, for the drive and limit cards. */
export interface Bar {
	channel: string;
	label: string;
	value: number | null;
	bound: number | null;
	unit: string;
	/** Said beside the number when the bar is over its bound or scaled to it. */
	flag?: string | null;
}

/** Each drive's last peak against its ceiling; a drive scaled to its ceiling says so. */
export function driveBars(drives: readonly { channel: string; ceiling_vpk: number }[], last: MimoTwrPlayRow | null): Bar[] {
	return drives.map((d, j) => {
		const v = last?.drive_vpk[j] ?? null;
		const scaled = last?.limited && v !== null && v >= d.ceiling_vpk * 0.999;
		return { channel: d.channel, label: `Drive ${d.channel}`, value: v, bound: Number.isFinite(d.ceiling_vpk) ? d.ceiling_vpk : null, unit: 'V pk', flag: scaled ? 'Scaled to its ceiling' : null };
	});
}

/** Each limit channel's last peak against its peak bound (or its running rms bound when it has only that). */
export function limitBars(limits: readonly { channel: string; peak: number | null; running_rms: number | null }[], last: MimoTwrPlayRow | null, unitOf: (channel: string) => string): Bar[] {
	return limits.map((l, k) => {
		const v = last?.limit_peak[k] ?? null;
		const tripped = last?.trip && last.trip.channel === l.channel && (last.trip.kind === 'limit_peak' || last.trip.kind === 'limit_rms');
		return { channel: l.channel, label: `Channel ${l.channel}`, value: v, bound: l.peak ?? l.running_rms, unit: unitOf(l.channel), flag: tripped ? 'Tripped the run' : null };
	});
}
