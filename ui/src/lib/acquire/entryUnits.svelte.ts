/**
 * The unit a setup's masses, velocities and displacements are typed and shown in: the display
 * system's, where the control service holds pounds and inches. A field that states `lb`, `in/s`,
 * `in` or `mil` shows and takes the metric unit under a metric system, and what it holds, and so
 * what is sent, stays in the setup's own. Every other setup quantity is typed in the unit of its
 * channel, which the channel table states.
 */
import type { DisplayUnit } from '$lib/forms/params';
import { formatNumber } from '$lib/viz/format';
import { shownNumber } from './shownNumber';

export interface EntryUnit {
	unit: string;
	/** What takes a number typed in `unit` to the setup's own. */
	toWire: number;
}

/** What the control service holds each quantity in. */
const HELD = { lb: ['mass', 0.45359237], 'in/s': ['velocity', 0.0254], in: ['length', 0.0254], mil: ['length', 0.0000254] } as const;
type HeldUnit = keyof typeof HELD;
/** A slug or a slinch is a unit nobody weighs a fixture in: the inch and foot systems keep what the service holds. */
const METRIC = /^(k?g|[cm]?m(\/s)?)$/;

let entries = $state.raw<Partial<Record<HeldUnit, EntryUnit>>>({});

/** The display system changed: `quantities` as `units.system` answers them. */
export function setEntryUnits(quantities: Record<string, DisplayUnit>): void {
	entries = Object.fromEntries(
		(Object.keys(HELD) as HeldUnit[]).flatMap((held) => {
			const [quantity, si] = HELD[held];
			const q = quantities[quantity];
			return q && METRIC.test(q.unit) ? [[held, { unit: q.unit, toWire: q.to_si / si }]] : [];
		})
	);
}

/** What a field that states `unit` is typed in, or null where that is `unit` itself. What follows the unit ("in/s pk") stays. */
export function entryFor(unit: string | undefined): EntryUnit | null {
	const [, held, rest] = /^(lb|in\/s|in|mil)( .*)?$/.exec(unit ?? '') ?? [];
	const entry = held ? entries[held as HeldUnit] : undefined;
	return entry ? { unit: `${entry.unit}${rest ?? ''}`, toWire: entry.toWire } : null;
}

/** A held number with its unit, as it is shown: `50 in/s`, or `1.27 m/s` under a metric system. */
export function withUnit(value: number, unit: string): string {
	const entry = entryFor(unit);
	return entry ? `${shownNumber(Number((value / entry.toWire).toPrecision(6)))} ${entry.unit}` : `${shownNumber(value)} ${unit}`;
}

/** A worked-out number as it is read, to `digits`: `50.12 in/s pk`, or `1.273 m/s pk` under a metric system. */
export function readOut(value: number, unit: string, digits = 4): string {
	const entry = entryFor(unit);
	return `${formatNumber(entry ? value / entry.toWire : value, digits)} ${entry?.unit ?? unit}`;
}
