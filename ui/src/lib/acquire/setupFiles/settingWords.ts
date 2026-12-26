/**
 * The members of a setup and their values in words, for a list a person reads: a setup's member is
 * named for the wire (`max_rise_db_per_s`), and no screen shows that name.
 */

import { counted } from '$lib/viz/format';
import { entryFor } from '../entryUnits.svelte';
import { shownNumber } from '../shownNumber';

/** The unit a member's name ends in, the longest first. */
const UNITS: [RegExp, string][] = [
	[/_db_per_iter$/, 'dB per correction'],
	[/_db_per_pulse$/, 'dB per pulse'],
	[/_db_per_s$/, 'dB/s'],
	[/_db_oct$/, 'dB/octave'],
	[/_oct_per_min$/, 'octaves/min'],
	[/_hz_per_s$/, 'Hz/s'],
	[/_g2_hz$/, 'g²/Hz'],
	[/_vrms$/, 'V rms'],
	[/_vpk$/, 'V peak'],
	[/_ips$/, 'in/s'],
	[/_pct$/, '%'],
	[/_percent$/, '%'],
	[/_deg$/, 'degrees'],
	[/_hz$/, 'Hz'],
	[/_db$/, 'dB'],
	[/_ms$/, 'ms'],
	[/_lb$/, 'lb'],
	[/_mil$/, 'mil'],
	[/_in$/, 'in'],
	[/_pk$/, 'peak'],
	[/_v$/, 'V'],
	[/_g$/, 'g'],
	[/_s$/, 's']
];

/** Members whose name says nothing by its parts. */
const WHOLE: Record<string, string> = {
	abort_vpk: 'abort (V peak)',
	abort_vrms: 'abort (V rms)',
	bands_per_octave: 'bands per octave',
	abort_bands_per_octave: 'abort bands per octave',
	accel_g: 'acceleration (g)',
	article: 'test article',
	beta: 'correction gain',
	blend_w: 'prediction weight',
	bounds_g: 'bounds (g)',
	cola: 'constant output level',
	db: 'level (dB)',
	detrend: 'mean or trend taken out',
	df_hz: 'line spacing (Hz)',
	disp_pkpk_in: 'displacement peak to peak (in)',
	disp_pp_in: 'displacement peak to peak (in)',
	displacement_pkpk: 'displacement peak to peak',
	dof_bands: 'bands by control',
	dofs: 'degrees of freedom',
	down_db: 'below (dB)',
	drive_vpk_abort: 'drive abort (V peak)',
	drive_vpk_ceiling: 'drive ceiling (V peak)',
	drive_vrms: 'drive (V rms)',
	drive_vrms_limit: 'drive limit (V rms)',
	drives: 'drive',
	exclusion_hz: 'kept clear about a tone (Hz)',
	f_hi_hz: 'highest frequency (Hz)',
	f_lo_hz: 'lowest frequency (Hz)',
	for_cycles: 'for (cycles)',
	for_s: 'for (s)',
	freq_hz: 'frequency (Hz)',
	freqs_hz: 'frequencies (Hz)',
	frequencies_hz: 'frequencies (Hz)',
	frf_mode: 'frequency response model',
	fs_hz: 'sample rate (Hz)',
	full_level_s: 'time at full level (s)',
	full_level_duration_s: 'time at full level (s)',
	g_pk: 'amplitude (g peak)',
	hi_hz: 'to (Hz)',
	highpass_hz: 'high-pass filter (Hz)',
	hz: 'frequency (Hz)',
	hz_per_s: 'rate (Hz/s)',
	id: 'choice',
	im: 'imaginary parts',
	kd: 'derivative gain',
	ki: 'integral gain',
	kinematics_hp_hz: 'high-pass filter for velocity and displacement (Hz)',
	kp: 'proportional gain',
	len: 'length',
	lo_hz: 'from (Hz)',
	mag: 'magnitude',
	max_vpk: 'largest drive (V peak)',
	max_vrms: 'largest drive (V rms)',
	n: 'number',
	n_avg: 'averages',
	n_pts: 'frame (points)',
	nfft: 'frame (points)',
	oct_per_min: 'rate (octaves/min)',
	off_s: 'off at (s)',
	on_s: 'on at (s)',
	pct: 'percent',
	post: 'after the pulse',
	pre: 'before the pulse',
	psd_g2_hz: 'level (g²/Hz)',
	q: 'Q',
	re: 'real parts',
	reference_limits: 'reference limits',
	review_after_sysid: 'review after identification',
	sha256: 'checksum',
	srs: 'response spectrum',
	table_db: 'levels (dB)',
	taper_frac: 'end taper (share of the reference)',
	tick_ms: 'control step (ms)',
	control_tick_s: 'control step (s)',
	up_db: 'above (dB)',
	velocity_ips: 'velocity (in/s)',
	volts_pk: 'V peak',
	zeta: 'damping ratio'
};

/** Shortened words, wherever they stand in a name. */
const PARTS: Record<string, string> = {
	accel: 'acceleration',
	avg: 'averages',
	bw: 'bandwidth',
	cols: 'columns',
	disp: 'displacement',
	dof: 'control',
	env: 'envelope',
	frac: 'fraction',
	frf: 'frequency response',
	fs: 'sample rate',
	h: 'model',
	hi: 'highest',
	hp: 'high-pass',
	im: 'imaginary',
	iters: 'corrections',
	iterations: 'corrections',
	iter: 'correction',
	law: 'control law',
	lo: 'lowest',
	max: 'largest',
	min: 'least',
	prep: 'preparation',
	pkpk: 'peak to peak',
	pp: 'peak to peak',
	psd: 'spectral density',
	pts: 'points',
	ref: 'reference',
	repeat: 'repeat',
	rms: 'rms',
	sysid: 'identification',
	tol: 'tolerance',
	vpk: 'V peak',
	vrms: 'V rms'
};

const parts = (name: string): string =>
	name
		.split('_')
		.map((word) => PARTS[word] ?? word)
		.join(' ');

/** What the member `key` of a setup is called, with its unit. */
export function wordsOf(key: string): string {
	if (WHOLE[key]) return WHOLE[key].replace(/\(([^()]+)\)$/, (all, unit) => (entryFor(unit) ? `(${entryFor(unit)!.unit})` : all));
	const unit = UNITS.find(([end]) => end.test(key));
	return unit ? `${parts(key.replace(unit[0], ''))} (${entryFor(unit[1])?.unit ?? unit[1]})` : parts(key);
}

/** The unit the control service holds the member `key` in. */
const heldIn = (key: string): string | undefined => /\(([^()]+)\)$/.exec(WHOLE[key] ?? '')?.[1] ?? UNITS.find(([end]) => end.test(key))?.[1];

/** The control laws by the name their catalog gives them, for one the screen's catalog does not hold. */
const CHOICES: Record<string, string> = {
	fd_correct: 'frequency-domain correction',
	twr_correct: 'frequency-domain correction',
	pinv_closed: 'pseudo-inverse, closed loop',
	servo_blend: 'servo blend',
	srs_ratio: 'SRS ratio',
	wavsyn: 'wave synthesis',
	srs: 'response spectrum',
	pvss: 'pseudo-velocity spectrum'
};

const said = (v: string): string => (v === '' ? 'blank' : (CHOICES[v] ?? (/^[a-z0-9]+(_[a-z0-9]+)+$/.test(v) ? parts(v) : /^[0-9a-f]{64}$/.test(v) ? `${v.slice(0, 12)}...` : v)));

/** Longer than this, a value is counted and not written out. */
const LONG = 140;

/** A value in words: a record as its members, an empty one as "none", a long one as what it holds. */
export function valueWords(v: unknown, /** The member it is of, whose unit it is shown in. */ key = ''): string {
	if (v === null || v === undefined) return 'none';
	if (typeof v === 'boolean') return v ? 'yes' : 'no';
	if (typeof v === 'number') {
		const entry = entryFor(heldIn(key));
		return shownNumber(entry ? Number((v / entry.toWire).toPrecision(6)) : v);
	}
	if (typeof v === 'string') return said(v);
	if (Array.isArray(v)) {
		if (!v.length) return 'none';
		if (v.length > 24 && v.every((x) => typeof x === 'number')) return `${v.length} numbers, ${valueWords(v[0], key)} to ${valueWords(v[v.length - 1], key)}`;
		const all = v.map((x) => (x && typeof x === 'object' ? `(${valueWords(x)})` : valueWords(x, key))).join(', ');
		return all.length <= LONG ? all : counted(v.length, v.every((x) => typeof x === 'number') ? 'number' : 'entry', v.every((x) => typeof x === 'number') ? 'numbers' : 'entries');
	}
	const members = Object.entries(v as Record<string, unknown>);
	if (!members.length) return 'none';
	const all = members.map(([k, each]) => `${k === 'law' && typeof each === 'string' ? 'kind' : wordsOf(k)} ${valueWords(each, k)}`).join(', ');
	return all.length <= LONG ? all : counted(members.length, 'setting');
}

/** Of a list longer than `most`, its two ends and how many there are; a line that repeats the one before it is said once. */
export function shortList(lines: readonly string[], most = 6): { lines: string[]; all: string[] | null } {
	const once = lines.filter((line, i) => line !== lines[i - 1]);
	if (once.length <= most) return { lines: once, all: null };
	return { lines: [`${once.length} points, from ${once[0]} to ${once[once.length - 1]}`], all: once };
}
