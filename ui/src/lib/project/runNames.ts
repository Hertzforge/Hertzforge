/**
 * The words for what a run keeps. A run's folder names its results as the control service writes
 * them (`control_psd`), and the project a run is opened in keeps those names, which reports and
 * operations look the results up by. A person reads the words here instead, everywhere the shell
 * names an object of a project: the tree, the forms, and a view's title, legend and tables.
 */

import type { ReadingRow, Series, SeriesGroup, View } from '$lib/protocol/types';

/** Every result and stream a run keeps, by the name it is kept under. */
export const RUN_NAMES: Readonly<Record<string, string>> = {
	inputs: 'Inputs',
	drives: 'Drives',

	control_psd: 'Control PSD',
	response_psd: 'Response PSD',
	residual_psd: 'Residual PSD',
	drive_psd: 'Drive PSD',
	control_spectra: 'Control Spectra',
	drive_spectra: 'Drive Spectra',
	control_sdm: 'Control Spectral Matrix',
	drive_sdm: 'Drive Spectral Matrix',
	spectra: 'Spectra',
	band_levels: 'Band Levels',
	channel_levels: 'Channel Levels',
	floor_levels: 'Floor Levels',
	drive_levels: 'Drive Levels',
	tone_levels: 'Tone Levels',
	control_trace: 'Control Trace',

	identification: 'Identification',
	identification_frf: 'Identified FRF',
	identification_coherence: 'Identification Coherence',
	identification_response: 'Identification Response',
	identification_drive: 'Identification Drive',
	identification_noise: 'Identification Noise',
	identification_cross: 'Identification Cross Spectra',
	identification_trust: 'Identification Trust',

	pulses: 'Pulses',
	pulse_reference: 'Pulse Reference',
	pulse_srs: 'Pulse SRS',
	pulse_drives: 'Pulse Drives',
	srs_reference: 'Reference SRS',
	synthesis: 'Synthesis',
	seed: 'Seed',

	reference: 'Reference',
	target: 'Target',
	prediction: 'Prediction',
	plays: 'Plays',
	last_drive: 'Last Drive',
	drive_tables: 'Drive Tables',
	law_calls: 'Law Calls',
	survey: 'Survey',
	playback_check: 'Playback Check',
	playback_outcome: 'Playback Outcome',

	modal_frf: 'Modal FRF',
	modal_coherence: 'Modal Coherence',
	modal_reference_spectra: 'Modal Reference Spectra',
	modal_frames: 'Modal Frames',
	modal_outcome: 'Modal Outcome',

	finder_limit: 'Model Finder Limit',
	finder_outcome: 'Model Finder Outcome',
	finder_bursts: 'Model Finder Bursts'
};

/** Every test type, by the name a run's record keeps it under. */
export const TEST_NAMES: Readonly<Record<string, string>> = {
	random: 'Random',
	sine: 'Sine',
	mixed: 'Mixed Mode',
	classical_shock: 'Classical Shock',
	srs: 'SRS',
	twr: 'TWR',
	mimo_random: 'MIMO Random',
	mimo_shock: 'MIMO Shock',
	mimo_sine: 'MIMO Sine',
	mimo_mixed: 'MIMO Mixed Mode',
	mimo_twr: 'MIMO TWR',
	recorder: 'Recorder',
	explorer: 'Explorer',
	playback: 'Playback',
	modal_test: 'Modal Test',
	model_finder: 'Model Finder'
};

/** Names with a number in them: a recording, and a limit channel's readings. */
const NUMBERED: readonly [RegExp, (n: string) => string][] = [
	[/^rec_0*(\d+)$/, (n) => `Recording ${n}`],
	[/^limit_ch(\d+)$/, (n) => `Limit Channel ${n}`]
];

function keptAs(name: string): string | null {
	if (Object.hasOwn(RUN_NAMES, name)) return RUN_NAMES[name];
	for (const [form, said] of NUMBERED) {
		const m = form.exec(name);
		if (m) return said(m[1]);
	}
	return null;
}

/** A name with an underscore, standing alone (not in a path): no person's words are written so. */
const INTERNAL = /(?<![\w./\\-])[a-z]+(?:_[a-z0-9]+)+(?![\w/\\-]|\.\w)/g;
const inWords = (text: string): string => text.replace(INTERNAL, (name) => keptAs(name) ?? TEST_NAMES[name] ?? name);

/** What an object holds, with the test a run record is of in words (`mimo_twr run, completed`). */
export const holdsSaid = (holds: string): string => holds.replace(/^([a-z_]+)(?= run\b)/, (test) => TEST_NAMES[test] ?? test);

/** A stream's name with the shots it holds after it, where one run made several (`inputs pulse 3`). */
const SHOTS = /^(inputs|drives) ([a-z]+(?: \d+)?)$/;

/** An object's name as a person reads it: a run's result in words, any other name as it was given. */
export function nameSaid(name: string): string {
	const [, bare, again] = /^(.*?)( \(\d+\))?$/s.exec(name) as RegExpExecArray;
	const kept = keptAs(bare);
	if (kept !== null) return kept + (again ?? '');
	const shots = SHOTS.exec(bare);
	return shots ? `${RUN_NAMES[shots[1]]}, ${shots[2]}${again ?? ''}` : inWords(name);
}
/** A stream's plain name, only where the services write an object's name: first, or after a join, and before one. */
const STREAM = /(^| \+ |, )((?:inputs|drives)(?: (?:pulse|play|shot|identification|probe|estimate)(?: \d+)?)?(?: \(\d+\))?)(?=$| \+ |, |: )/g;

/** A line of a view with each run name in it in words. */
export function textSaid(text: string): string {
	// a title of several objects, and of nothing else (`inputs and drives`)
	const several = text.split(' and ');
	if (several.length > 1 && several.every((n) => nameSaid(n) !== n)) return several.map(nameSaid).join(' and ');
	return inWords(text.replace(STREAM, (_all, before: string, name: string) => before + nameSaid(name)));
}

const said = (list: string[]): string[] => {
	const out = list.map(textSaid);
	return out.some((s, i) => s !== list[i]) ? out : list;
};

/** A table's rows, each cell in words. */
export const rowsSaid = (rows: string[][]): string[][] => rows.map(said);

const seen = new WeakMap<View, View>();

/**
 * A view with every run name in its title, its legend, its ticks and its tables in words; the view
 * itself where it holds none. A table that is typed into or picked from keeps its cells, which go
 * back to the service as they are.
 */
export function viewSaid(view: View): View {
	const known = seen.get(view);
	if (known) return known;
	const patch: Record<string, unknown> = {};
	const v = view as unknown as Record<string, unknown>;
	const put = (key: string, value: unknown) => {
		if (value !== v[key]) patch[key] = value;
	};
	if (typeof v.title === 'string') put('title', textSaid(v.title));
	for (const key of ['records', 'channels', 'labels']) if (Array.isArray(v[key]) && (v[key] as unknown[]).every((x) => typeof x === 'string')) put(key, said(v[key] as string[]));
	for (const key of ['rows', 'columns']) {
		const axis = v[key] as { ticks?: unknown } | undefined;
		if (axis && !Array.isArray(axis) && Array.isArray(axis.ticks)) {
			const ticks = said(axis.ticks as string[]);
			if (ticks !== axis.ticks) patch[key] = { ...axis, ticks };
		}
	}
	if (view.view === 'spectrum') {
		if (view.series.some((s) => textSaid(s.name) !== s.name)) patch.series = view.series.map((s): Series => ({ ...s, name: textSaid(s.name) }));
		if (view.groups?.some((g) => textSaid(g.label) !== g.label)) patch.groups = view.groups.map((g): SeriesGroup => ({ ...g, label: textSaid(g.label) }));
	}
	if (view.view === 'reading') {
		// the test a run record is of stands alone as its value
		const read = (row: ReadingRow): ReadingRow => (typeof row.value === 'string' ? { ...row, value: row.label === 'Test' ? (TEST_NAMES[row.value] ?? row.value) : textSaid(row.value) } : row);
		const rows = view.rows.map(read);
		if (rows.some((r, i) => r.value !== view.rows[i].value)) patch.rows = rows;
	}
	if (view.view === 'table' && !view.edit && !view.select) {
		put('columns', said(view.columns));
		const rows = rowsSaid(view.rows);
		if (rows.some((r, i) => r !== view.rows[i])) patch.rows = rows;
	}
	const out = Object.keys(patch).length ? ({ ...view, ...patch } as View) : view;
	seen.set(view, out);
	if (out !== view) seen.set(out, out);
	return out;
}
