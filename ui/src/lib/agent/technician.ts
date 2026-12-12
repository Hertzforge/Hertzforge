/**
 * The technician's setup checklist, from the module's setup as the station holds it: the
 * fixture, each enabled channel of the channel table (what it is, where it plugs in, its
 * sensitivity and direction), the cables and the amplifier. A person ticks each item at the
 * shaker; Setup is ready (Gate 2) is theirs to say once every item is ticked.
 */
import type { ChannelRow } from '$lib/protocol/types';

export interface ChecklistItem {
	id: string;
	title: string;
	detail: string;
}

const ROLE: Record<string, string> = { control: 'Control', monitor: 'Monitor', drive: 'Drive', reference: 'Reference' };

function num(v: number): string {
	return Number.isInteger(v) ? String(v) : String(Number(v.toPrecision(4)));
}

/** The checklist for a channel table's enabled rows. */
export function checklistOf(rows: readonly ChannelRow[]): ChecklistItem[] {
	const channels = rows
		.filter((r) => r.enabled)
		.map((r): ChecklistItem => {
			const name = r.description.trim() || `Channel ${r.index + 1}`;
			const where = r.physical ? `${r.physical.device}/${r.physical.channel}` : 'no input chosen';
			const detail = [
				`${ROLE[r.role] ?? r.role}`,
				`${num(r.sensitivity_mv_per_eu)} mV/${r.units}`,
				r.interface === 'iepe' ? 'IEPE' : null,
				r.direction ? `measuring ${r.direction}` : null,
				r.polarity === 'negative' ? 'polarity reversed' : null,
				r.serial_number ? `serial ${r.serial_number}` : null
			]
				.filter((x): x is string => !!x)
				.join(' · ');
			return { id: `ch-${r.index}`, title: `${name} on ${where}`, detail };
		});
	return [
		{ id: 'fixture', title: 'Fixture mounted and fastened for this setup', detail: 'As the test plan says, at its torque.' },
		...channels,
		{ id: 'cables', title: 'Cables strain-relieved, area clear', detail: 'Nobody near the shaker or the fixture.' },
		{ id: 'amplifier', title: 'Amplifier ready', detail: 'Connected and at its gain; it is powered only after the setup is ready.' }
	];
}
