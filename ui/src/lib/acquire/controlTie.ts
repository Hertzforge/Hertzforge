/**
 * The controls a held reference matrix belongs to. Its rows and columns are quantities at places
 * on the article, not channel numbers: with two sensors exchanged the channels read the same and
 * every value would go to the wrong place. A reference that came with a setup or a seed therefore
 * keeps its controls' DOFs, in order, and goes to no others unless the operator says so.
 */
import type { ChannelRow } from '$lib/protocol/types';

/** What names the control at `row`: its DOF where the row states one, else its name, else its channel. */
export function dofLabel(row: ChannelRow): string {
	const way = row.direction?.trim().toUpperCase();
	if (row.node !== null && row.node !== undefined && way) return `${row.node}${/[+-]$/.test(way) ? way : `${way}+`}`;
	return row.description.trim() || `channel ${row.index}`;
}

/** The names of the controls on `channels`, in that order; two alike are told apart by their channel. */
export function tieOf(channels: readonly number[], rows: readonly ChannelRow[]): string[] {
	const names = channels.map((ch) => {
		const row = rows.find((r) => r.index === ch);
		return row ? dofLabel(row) : `channel ${ch}`;
	});
	return names.map((n, i) => (names.filter((x) => x === n).length > 1 ? `${n} (channel ${channels[i]})` : n));
}

export const sameTie = (a: readonly string[], b: readonly string[]): boolean => a.length === b.length && a.every((x, i) => x === b[i]);

/** Why a reference held for `was` is not used with the controls `now`. */
export function untiedWords(was: readonly string[], now: readonly string[]): string {
	const keep = was.length === now.length ? ', or keep it for these controls under Reference' : '';
	return `The reference held is for the controls ${was.join(', ')}, in that order, and this setup's are ${now.join(', ') || 'none'}, so it is not used. Open the setup or take the seed again${keep}.`;
}
