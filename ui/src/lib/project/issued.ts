/**
 * The revisions the project's environments issued, named one way wherever one is chosen or listed:
 * the name given at issue, the letter, the date and whether it is in force, as the service says it
 * (`label`), and the ones in force first.
 */
import type { IssuedRevision, ProjectObject } from '$lib/protocol/types';

/** The ones in force first, and of each the last issued first. */
export function newestIssued<T extends { issued: Pick<IssuedRevision, 'at' | 'superseded_by'> }>(list: readonly T[]): T[] {
	return list.toSorted((a, b) => Number(!!a.issued.superseded_by) - Number(!!b.issued.superseded_by) || b.issued.at.localeCompare(a.issued.at));
}

/** Every revision issued, with the object it is. */
export function revisionsOf(objects: readonly ProjectObject[]): (IssuedRevision & { object: string })[] {
	return newestIssued(objects.flatMap((o) => (o.issued ?? []).map((issued) => ({ object: o.name, issued })))).map(({ object, issued }) => ({ ...issued, object }));
}

/** What an object was issued as, in words; null for one that was not. */
export function issuedWords(object: ProjectObject | undefined): string | null {
	return object?.issued?.length ? newestIssued(object.issued.map((issued) => ({ issued }))).map(({ issued }) => issued.label).join('; ') : null;
}

/** An issued object in a list: its name too, where that is not the name and the letter it was issued under. */
export function namedIssued(name: string, issued: Pick<IssuedRevision, 'specification' | 'revision' | 'label'>): string {
	return [issued.specification, `${issued.specification} Revision ${issued.revision}`].includes(name) ? issued.label : `${name}, issued as ${issued.label}`;
}
