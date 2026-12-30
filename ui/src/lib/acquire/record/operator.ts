/**
 * Who runs the test and what is tested, put into a setup's run record: the operator from the project,
 * or from the name given at "Who is at the station?", and the article from the project. Each draft is
 * offered them once, and only where it says nothing: what was typed stays, and what was cleared stays
 * cleared. When the project or the person changes, what the last one gave goes with it.
 */
type Field = 'operator' | 'article';

interface Draft {
	setup: { record: Partial<Record<Field, string>> };
	locked: boolean;
}

/** What each draft's record was offered. */
const offered = new WeakMap<object, Partial<Record<Field, string>>>();

export function offerRecord(host: Draft, field: Field, value: string | null | undefined): void {
	if (host.locked) return;
	const record = host.setup.record;
	const was = offered.get(record) ?? {};
	const before = was[field];
	const now = value ?? '';
	if (before === now || (before === undefined && !now)) return;
	if (before === undefined ? !record[field]?.trim() : record[field] === before) record[field] = now;
	offered.set(record, { ...was, [field]: now });
}
