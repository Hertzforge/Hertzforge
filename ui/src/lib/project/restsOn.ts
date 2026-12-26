/**
 * What rests on objects about to be deleted, in words, and the question asked first. The service
 * says it (`project.rests_on`); beside one that does not, what the summary itself holds is said:
 * the events that read an object as a source.
 */
import type { ProjectSummary } from '$lib/protocol/types';

/** `project.rests_on`: for each object something rests on, what does ("read by step 3 of Ascent Derivation"). */
export interface RestsOn {
	rests: { name: string; on: string[] }[];
}

/** One thing that rests on an object that goes. */
export interface Resting {
	of: string;
	words: string;
}

export const saidToRest = (said: RestsOn): Resting[] => said.rests.flatMap((each) => each.on.map((words) => ({ of: each.name, words })));

export function restsInSummary(summary: Pick<ProjectSummary, 'objects'> | null, names: string[]): Resting[] {
	const going = new Set(names);
	const out: Resting[] = [];
	for (const o of summary?.objects ?? []) {
		if (going.has(o.name)) continue;
		for (const event of o.events ?? []) {
			for (const source of event.sources) if (going.has(source.object)) out.push({ of: source.object, words: `the event ${event.name} of ${o.name}` });
		}
		for (const set of o.between ?? []) if (going.has(set)) out.push({ of: set, words: o.name });
	}
	return out;
}

const LISTED = 8;

/** The question before a deletion, or null when nothing rests on what goes. */
export function deletionQuestion(names: string[], rests: Resting[], unsure: boolean, some?: string): string | null {
	const what = some ?? (names.length === 1 ? names[0] : `these ${names.length} objects`);
	if (rests.length) {
		const lines = rests.map((r) => (names.length === 1 ? r.words : `${r.of}: ${r.words}`));
		const more = lines.length > LISTED ? [`and ${lines.length - LISTED} more`] : [];
		return `Delete ${what}? ${rests.length === 1 ? 'This rests on it' : `${rests.length} things rest on ${names.length === 1 ? 'it' : 'them'}`}:\n\n${[...lines.slice(0, LISTED), ...more].join('\n')}`;
	}
	if (unsure) return `Delete ${what}? This project holds a derivation, and its steps may read ${names.length === 1 ? 'it' : 'them'}.`;
	return null;
}
