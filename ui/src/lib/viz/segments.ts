import type { Region } from '$lib/protocol/types';

const figure = (x: number): string => String(Number(x.toPrecision(4)));

/** The named segments of a view in words, a line to a name: where a stage draws spans it cannot write in, the words say which is which. */
export function segmentWords(regions: Region[], unit = 's'): string[] {
	const by = Map.groupBy(regions.filter((r) => r.kind === 'segment' && r.label), (r) => `${r.label}\n${r.status === 'warn'}`);
	return [...by.values()].map((alike) => {
		const at = alike.slice(0, 3).map((r) => (r.x0 === r.x1 ? figure(r.x0) : `${figure(r.x0)} to ${figure(r.x1)}`) + (unit ? ` ${unit}` : ''));
		return `${alike[0].label}: ${at.join(', ')}${alike.length > 3 ? ` and ${alike.length - 3} more` : ''}${alike[0].status === 'warn' ? ' (waits for an answer)' : ''}`;
	});
}

/** Which names of segments can be written without one over another: along each row from the left, those that begin clear of the last one written. */
export function namesApart(names: { row: number; left: number; text: string }[], perLetter = 6.8): boolean[] {
	const out = names.map(() => false);
	const ends = new Map<number, number>();
	for (const k of names.map((_, i) => i).sort((a, b) => names[a].left - names[b].left)) {
		const { row, left, text } = names[k];
		if (left < (ends.get(row) ?? -Infinity)) continue;
		out[k] = true;
		ends.set(row, left + (text.length + 1) * perLetter);
	}
	return out;
}
