/**
 * Who runs the test, put into a setup's run record from the name given at "Who is at the station?".
 * Each draft is offered it once, and only where it names nobody: a name typed stays, and a name
 * cleared stays cleared. When another person says they are at the station, the name the last one
 * was given by goes with them.
 */
interface Draft {
	setup: { record: { operator: string } };
	locked: boolean;
}

/** The station's name each draft's record was offered. */
const offered = new WeakMap<object, string>();

export function offerOperator(host: Draft, name: string | null): void {
	if (!name || host.locked) return;
	const record = host.setup.record;
	const before = offered.get(record);
	if (before === name) return;
	if (before === undefined ? !record.operator.trim() : record.operator === before) record.operator = name;
	offered.set(record, name);
}
