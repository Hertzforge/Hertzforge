/**
 * A pulse test run higher or lower than its spec, as the service does it: the spec scaled, what a
 * run above it comes to, and the refusal until a person confirms it.
 */
import type { ShockAboveSpec, ShockAppliedScale, ShockSpecScale } from '../shock';

const RANGE = { peak_g: [0.001, 4], db: [-60, 12] } as const;
const round = (v: number, n = 3) => Number(v.toFixed(n));
const sized = ({ by, value }: ShockSpecScale) => value >= RANGE[by][0] && value <= RANGE[by][1];

/** What a scale multiplies every g by, 1 with none; a size the service refuses scales nothing. */
export function specFactor(scale: ShockSpecScale | null | undefined): number {
	if (!scale || !sized(scale)) return 1;
	return scale.by === 'db' ? 10 ** (scale.value / 20) : scale.value;
}

export interface PulseSpec {
	/** The spec's peak as sent, g, and what it is of ("g peak"). */
	peak_g: number;
	of: string;
	scale: ShockSpecScale | null | undefined;
	levels_db: number[];
	/** The scale's value in the configuration. */
	at: string;
}

type Item = { reason: 'out_of_range' | 'scale_above_spec' | 'level_above_spec'; message: string; field: string };

export function checkSpec({ peak_g, of, scale, levels_db, at }: PulseSpec): { errors: Item[]; warnings: Item[]; derived: { scale?: ShockAppliedScale; above_spec?: ShockAboveSpec } } {
	if (scale && !sized(scale)) {
		const [lo, hi] = RANGE[scale.by];
		return { errors: [{ reason: 'out_of_range', message: `The test spec's scale is ${scale.value}; it is from ${lo} to ${hi} ${scale.by === 'db' ? 'dB' : 'times'}.`, field: at }], warnings: [], derived: {} };
	}
	const warnings: Item[] = [];
	const derived: { scale?: ShockAppliedScale; above_spec?: ShockAboveSpec } = {};
	const factor = specFactor(scale);
	const run = round(peak_g * factor);
	const scaleDb = round(20 * Math.log10(factor));
	if (scale && factor !== 1) {
		const db = `${scaleDb > 0 ? '+' : ''}${round(scaleDb, 2)} dB`;
		const message = `Scaled ${scale.by === 'db' ? db : `${scale.value}x on peak g (${db})`}: ${run} ${of}, where the test spec is ${round(peak_g)} ${of}.`;
		derived.scale = { ...scale, db: scaleDb, spec_peak_g: round(peak_g), peak_g: run, message };
		if (scaleDb > 0) warnings.push({ reason: 'scale_above_spec', message: scale.by === 'db' ? `${message} Did you mean -${scale.value} dB?` : message, field: at });
	}
	levels_db.forEach((l, i) => {
		if (l > 0) warnings.push({ reason: 'level_above_spec', message: `+${l} dB is above the test spec${derived.scale ? ' as scaled' : ''}: ${round(run * 10 ** (l / 20))} ${of}, where the spec is ${run} ${of}. Did you mean -${l} dB?`, field: `schedule.levels_db[${i}]` });
	});
	const top = Math.max(...levels_db);
	const total = round(top + scaleDb);
	if (total > 0 || top > 0) {
		const [db, spec] = total > 0 ? [total, round(peak_g)] : [top, run];
		const at = round(spec * 10 ** (db / 20));
		const unsigned = top > 0 ? top : scale?.by === 'db' ? scale.value : null;
		derived.above_spec = {
			db,
			spec_peak_g: spec,
			peak_g: at,
			message: `This run goes to ${at} ${of}, ${round(db, 2)} dB above the test spec${total > 0 ? '' : ' as scaled'} of ${spec} ${of}.`,
			...(unsigned === null ? {} : { question: `Did you mean -${unsigned} dB?` })
		};
	}
	return { errors: [], warnings, derived };
}
