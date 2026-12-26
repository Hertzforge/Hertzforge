import type { ReadingRow } from '$lib/protocol/types';

/** The row of a result card: one of the service's, or several of one name and status, said together. */
export interface ShownRow extends ReadingRow {
	/** What each of the rows says, in their order, once each; absent for a row that stands alone. */
	each?: { value: string; times: number }[];
	/** How many of the name there are in all, where the rows are a part of them. */
	of?: number;
}

/** A text of several words: a sentence, and not a figure or a name. */
const isSentence = (v: ReadingRow['value']): v is string => typeof v === 'string' && v.trim().split(/\s+/).length > 2;

/**
 * The rows with those that repeat brought together: sentences under one name and one status ("Note",
 * seventeen times) are one row that counts and lists them, and one said twice is said once.
 */
export function shownRows(rows: readonly ReadingRow[]): ShownRow[] {
	const keyOf = (row: ReadingRow) => (isSentence(row.value) && !row.unit ? `${row.status} ${row.label}` : null);
	const groups = new Map<string, ReadingRow[]>();
	for (const row of rows) {
		const key = keyOf(row);
		if (key !== null) groups.set(key, [...(groups.get(key) ?? []), row]);
	}
	return rows.flatMap((row): ShownRow[] => {
		const group = groups.get(keyOf(row) ?? '');
		if (!group || group.length === 1) return [row];
		if (group[0] !== row) return [];
		const said = new Map<string, number>();
		for (const { value } of group) said.set(String(value), (said.get(String(value)) ?? 0) + 1);
		return [{ ...row, each: [...said].map(([value, times]) => ({ value, times })) }];
	});
}
