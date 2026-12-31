/**
 * A test setup as the project holds it (the `test_setup` kind, `project.save_setup`,
 * `project.open_setup`), and the checks a setup passes before it may fill a test's draft.
 *
 * Opening a setup fills the draft and nothing else. Before it does:
 *
 * - a setup for another test module is refused;
 * - a setup written under another protocol than the control service speaks is refused, and so is
 *   any setup while the control service is not connected, since nothing could check it;
 * - a setup made with a different channel table is flagged, row by row, and opens only when the
 *   operator says so;
 * - a setup the screen's draft cannot hold exactly (a member it would drop, add or change) is
 *   flagged, member by member, and opens only when the operator says so. Nothing is adapted
 *   without being named.
 *
 * Once in the draft, the setup goes through the same configure call and checks as one typed in.
 */

import type { ChannelRow } from '$lib/protocol/types';
import { sameKey } from '../setup';

/** The test modules, by the name a run's manifest gives its test. */
export type SetupModule = 'random' | 'sine' | 'mixed' | 'classical_shock' | 'srs' | 'twr' | 'explorer' | 'recorder' | 'mimo_random' | 'mimo_shock' | 'mimo_sine' | 'mimo_mixed' | 'mimo_twr' | 'playback' | 'modal_test' | 'model_finder';

export const SETUP_MODULES: readonly SetupModule[] = ['random', 'sine', 'mixed', 'classical_shock', 'srs', 'twr', 'explorer', 'recorder', 'mimo_random', 'mimo_shock', 'mimo_sine', 'mimo_mixed', 'mimo_twr', 'playback', 'modal_test', 'model_finder'];

/** Each module's name on its screen. */
export const MODULE_TITLES: Record<SetupModule, string> = {
	random: 'Random',
	sine: 'Sine',
	mixed: 'Mixed Mode',
	classical_shock: 'Classical Shock',
	srs: 'SRS',
	twr: 'TWR',
	explorer: 'Explorer',
	recorder: 'Recorder',
	mimo_random: 'MIMO Random',
	mimo_shock: 'MIMO Shock',
	mimo_sine: 'MIMO Sine',
	mimo_mixed: 'MIMO Mixed Mode',
	mimo_twr: 'MIMO TWR',
	playback: 'Playback',
	modal_test: 'Modal Test',
	model_finder: 'Model Finder'
};

/**
 * What the specification a setup was seeded from is, in a sentence naming it and its revision. One
 * in any state may seed a test, and the state is said wherever the setup goes.
 */
export interface SeedStanding {
	state: 'issued' | 'not_issued' | 'superseded' | 'changed' | 'marked';
	words: string;
}

/** How that sentence starts: a run keeps it at the head of its notes, and is found by it. */
const SEEDED_FROM = 'Setup seeded from ';

/** The one or two words that mark such a state at a glance, null for an issued specification as it was issued. */
export const standingMark = (origin: SetupOrigin): string | null => (origin.standing ? { issued: null, not_issued: 'Not issued', superseded: 'Superseded', changed: 'Changed since issue', marked: 'Marked' }[origin.standing.state] : null);

/** That sentence for a person whatever the state, and whether the setup was changed after the seed was taken. */
const seedSaid = (origin: SetupOrigin): string | null => (origin.standing ? `${origin.standing.words}${origin.edited ? ' The setup was changed after the seed was taken.' : ''}` : null);

/** `notes` headed by how the specification stands, as it was issued or not, an earlier seed's sentence taken off. */
export function marked(notes: string, standing: SeedStanding | undefined): string {
	const own = notes.split('\n').filter((line) => !line.trim().startsWith(SEEDED_FROM));
	return [...(standing ? [standing.words] : []), ...own].join('\n').replace(/\n$/, own.at(-1) === '' && own.length > 1 ? '\n' : '');
}

/** An issued specification by the name it was given at issue and its revision; null for one that is not issued. */
const issuedName = ({ issued }: Extract<SetupOrigin, { kind: 'seed' }>): string | null => (typeof issued?.specification === 'string' && typeof issued.revision === 'string' ? `"${issued.specification}", revision ${issued.revision}` : null);

/** What a draft was seeded from, in the service's words, and what a reference that was not measured is from, in the one sentence. */
export const seededWords = (origin: Extract<SetupOrigin, { kind: 'seed' }>): string | null => {
	const [stood, from] = [origin.standing?.words ?? null, origin.reference_from];
	return stood && from ? `${stood.replace(/\.$/, '')}; ${from.charAt(0).toLowerCase()}${from.slice(1)}` : stood;
};

/** Where a reference held with the setup came from, as a heading: never the way it was made, which the setup does not say. */
export const heldFrom = (origin: SetupOrigin | null | undefined): string => (origin?.kind === 'seed' ? `Seeded from ${issuedName(origin) ?? `"${origin.object}"`}` : origin?.kind === 'run' ? 'From the run its setup was opened from' : 'From the setup opened');

/** `config` as it is sent and saved: its notes headed from where the draft came from, whatever was deleted from them. */
export const headed = <C extends { notes?: string }>(config: C, origin: SetupOrigin | undefined): C => (origin?.standing ? { ...config, notes: marked(config.notes ?? '', origin.standing) } : config);

/** What stays true of a draft from one origin to the next: the specification it was seeded from, issued or not, whether it was `edited` since, and the controls its seed made. */
export const carried = (origin: SetupOrigin | undefined, edited = false): Pick<SetupOrigin, 'standing' | 'object' | 'checksum' | 'edited' | 'made_controls'> => ({
	...(origin?.standing ? { standing: origin.standing, ...(origin.object ? { object: origin.object, checksum: origin.checksum } : {}), ...(edited || origin.edited ? { edited: true } : {}) } : {}),
	...(origin?.made_controls?.length ? { made_controls: origin.made_controls } : {})
});

/**
 * Where a setup came from. A `seed` names the analysis object that filled part of it and the
 * object's SHA-256, so the setup says which version of the object it took.
 */
export type SetupOrigin = { standing?: SeedStanding; /** The object it was first seeded from and its SHA-256, kept once it is saved or changed: the service says from them what the specification is now. */ object?: string; checksum?: string; /** It was changed after the seed was taken. */ edited?: boolean; /** The channels a seed made controls: no run arms while one has no abort limits. */ made_controls?: number[] } & (
	| { kind: 'typed' }
	| { kind: 'setup'; name: string }
	| { kind: 'run'; run_uid?: string; run_id?: string; name?: string }
	| { kind: 'seed'; object: string; checksum: string; fills?: string; also?: { object: string; checksum: string }[]; issued?: Record<string, unknown>; marks?: string[]; /** What a reference that was not measured is from, a sentence. */ reference_from?: string }
);

/** The channel table a setup was made with, each member when known. */
export interface SetupTable {
	rows?: ChannelRow[];
	revision?: number;
	sha256?: string;
}

/** A test setup as `project.open_setup` answers it and `project.save_setup` takes it. */
export interface TestSetupObject {
	module: SetupModule;
	protocol: string;
	config: Record<string, unknown>;
	table: SetupTable;
	title: string;
	notes: string;
	origin: SetupOrigin;
	/** What the reference its configuration gives by SHA-256 is called; left out where it is not known. */
	reference_name?: string;
}

export interface SavedSetupEntry {
	name: string;
	module: SetupModule;
	title: string;
	protocol: string;
	origin: SetupOrigin;
	holds: string;
}

export interface RunEntry {
	name: string;
	module: string;
	title: string;
	run_uid: string;
	run_id: string;
	outcome: string;
	source?: string | null;
	has_config: boolean;
	holds: string;
}

export interface SetupListing {
	setups: SavedSetupEntry[];
	runs: RunEntry[];
}

/** JSON with every object's keys sorted, so the same setup always gives the same text. */
export function canonical(v: unknown): string {
	return JSON.stringify(sorted(v));
}

function sorted(v: unknown): unknown {
	if (Array.isArray(v)) return v.map(sorted);
	if (v && typeof v === 'object') {
		const o = v as Record<string, unknown>;
		return Object.fromEntries(
			Object.keys(o)
				.filter((k) => o[k] !== undefined)
				.sort()
				.map((k) => [k, sorted(o[k])])
		);
	}
	return v;
}

const isObject = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v);
const shown = (v: unknown, whole = false): string => {
	const text = JSON.stringify(v);
	return text === undefined ? 'nothing' : text.length > 40 && !whole ? `${text.slice(0, 37)}...` : text;
};

const NOT_KEPT = '); this screen does not keep it';

/** Where two configurations differ, member by member, in words: what `ours` drops, adds or changes. A long value is cut unless they are to be `whole`. */
export function configDifferences(theirs: unknown, ours: unknown, path = '', whole = false): string[] {
	if (sameKey(canonical(theirs), canonical(ours))) return [];
	if (isObject(theirs) && isObject(ours)) {
		const out: string[] = [];
		const keys = [...new Set([...Object.keys(theirs), ...Object.keys(ours)])].sort();
		for (const k of keys) {
			const at = path ? `${path}.${k}` : k;
			if (theirs[k] === undefined) out.push(`${at}: not in the setup; this screen adds ${shown(ours[k], whole)}`);
			else if (ours[k] === undefined) out.push(`${at}: in the setup (${shown(theirs[k], whole)}${NOT_KEPT}`);
			else out.push(...configDifferences(theirs[k], ours[k], at, whole));
		}
		return out;
	}
	if (Array.isArray(theirs) && Array.isArray(ours) && theirs.length === ours.length && theirs.length > 0) {
		// a list of the same length differs member by member
		return theirs.flatMap((t, i) => configDifferences(t, ours[i], path ? `${path}.${i}` : String(i), whole));
	}
	return [`${path || 'the setup'}: ${shown(theirs, whole)} in the setup; this screen would send ${shown(ours, whole)}`];
}

const ROW_WORDS: Record<string, string> = {
	enabled: 'on',
	role: 'role',
	units: 'units',
	sensitivity_mv_per_eu: 'sensitivity',
	range_max: 'range',
	physical: 'physical channel',
	interface: 'interface',
	iepe_bias_v: 'IEPE bias',
	polarity: 'polarity',
	control_group: 'control group',
	abort: 'kinematic aborts',
	description: 'description'
};

/** How the channel table a setup was made with differs from the one the service holds, by row. */
export function tableDifferences(made: ChannelRow[], now: ChannelRow[]): string[] {
	const out: string[] = [];
	const held = new Map(now.map((r) => [r.index, r]));
	const was = new Map(made.map((r) => [r.index, r]));
	for (const r of made) {
		const n = held.get(r.index);
		if (!n) {
			out.push(`Channel ${r.index}: in the setup's table, not in the table here`);
			continue;
		}
		const keys = [...new Set([...Object.keys(r), ...Object.keys(n)])].filter((k) => k !== 'index').sort();
		const changed = keys.filter((k) => canonical((r as unknown as Record<string, unknown>)[k]) !== canonical((n as unknown as Record<string, unknown>)[k]));
		if (changed.length) {
			out.push(
				`Channel ${r.index}: ${changed.map((k) => `${ROW_WORDS[k] ?? k} ${shown((r as unknown as Record<string, unknown>)[k])} in the setup, ${shown((n as unknown as Record<string, unknown>)[k])} here`).join('; ')}`
			);
		}
	}
	for (const n of now) if (!was.has(n.index)) out.push(`Channel ${n.index}: in the table here, not in the setup's table`);
	return out;
}

/** What a screen knows when it vets a setup to open. */
export interface VetContext {
	/** This screen's module. */
	module: SetupModule;
	/** The protocol the control service speaks, or null while it is not connected. */
	protocol: string | null;
	/** The channel table the control service holds, or null when it has not said. */
	rows: ChannelRow[] | null;
	/** The configuration this screen's draft would send after taking `config`, without taking it. */
	roundTrip: (config: Record<string, unknown>) => Record<string, unknown> | null;
}

/** The verdict on a setup to open: refused, with the reason; or the differences to confirm first. */
export interface Vetting {
	refused: string | null;
	/** Channel table differences: the setup was made with another table. */
	table: string[];
	/** Members the draft would drop, add or change. */
	config: string[];
}

/** Whether a setup may fill this screen's draft, and what the operator must see first. */
export function vetSetup(setup: TestSetupObject, ctx: VetContext): Vetting {
	const refuse = (refused: string): Vetting => ({ refused, table: [], config: [] });
	if (setup.module !== ctx.module) {
		const theirs = MODULE_TITLES[setup.module] ?? setup.module;
		return refuse(`This setup is for ${theirs}, not ${MODULE_TITLES[ctx.module]}. Open it on the ${theirs} screen.`);
	}
	if (ctx.protocol === null) return refuse('Connect to the control service first: an opened setup is checked by it before it can be applied.');
	if (setup.protocol !== ctx.protocol) {
		return refuse(`This setup was written under protocol ${setup.protocol}; the control service speaks ${ctx.protocol}. It is not opened, since its members may not mean the same.`);
	}
	if (!setup.config || typeof setup.config !== 'object') return refuse('The setup holds no configuration.');
	let ours: Record<string, unknown> | null;
	try {
		ours = ctx.roundTrip(setup.config);
	} catch (err) {
		return refuse(`This screen cannot read the setup: ${err instanceof Error ? err.message : String(err)}.`);
	}
	if (!ours) return refuse('This screen cannot make a setup from it.');
	const table = !setup.table?.rows
		? ['The setup does not say which channel table it was made with.']
		: ctx.rows === null
			? ['The control service has not said which channel table it holds.']
			: tableDifferences(setup.table.rows, ctx.rows);
	return { refused: null, table, config: droppedFirst(configDifferences(setup.config, ours)) };
}

/** The lines of a list of differences the panel shows before "and more". */
export const LINES_SHOWN = 12;

/** A list that will be cut names what the screen leaves out first and in one line, since each of those has to be read. */
function droppedFirst(lines: string[]): string[] {
	const dropped = lines.filter((l) => l.endsWith(NOT_KEPT));
	if (lines.length <= LINES_SHOWN || !dropped.length) return lines;
	const named = dropped.map((l) => `${l.slice(0, -NOT_KEPT.length).replace(': in the setup (', ' (')})`);
	return [`In the setup and not used here; each is left out: ${named.join(', ')}`, ...lines.filter((l) => !dropped.includes(l))];
}

/** What the list of saved setups says of `entry` on `module`'s screen, before it is opened. */
export function savedWords(entry: SavedSetupEntry, module: SetupModule): string {
	const title = MODULE_TITLES[entry.module] ?? entry.module;
	const said = seedSaid(entry.origin);
	// a seed's own sentence says where it came from, so what the setup holds does not say it again
	const holds = entry.module !== module ? `for ${title}` : said ? `${title} setup` : entry.holds;
	return [holds, said].filter(Boolean).join('. ');
}

const RECORD_PART = /^(title|operator|article|notes|specification|metadata|record)(\.|$)/;
const LIMITS_PART = /^(limits|limit_channels)(\.|$)|(^|\.)(drive_ceiling|drive_abort|max_drive|ceiling_v)/;

/** What was typed after a setup was opened, when it is only what a specification does not give: the run record, the limits. Null when a value of the test itself was changed. */
export function filledIn(opened: string, now: string): string | null {
	let parts: string[];
	try {
		parts = configDifferences(JSON.parse(opened), JSON.parse(now)).map((d) => d.split(':')[0].replace(/^config\./, ''));
	} catch {
		return null;
	}
	if (!parts.length || !parts.every((p) => RECORD_PART.test(p) || LIMITS_PART.test(p))) return null;
	const limits = parts.some((p) => LIMITS_PART.test(p));
	const record = parts.some((p) => RECORD_PART.test(p));
	return limits && record ? 'The limits and the run record were filled in here.' : limits ? 'The limits were filled in here.' : 'The run record was filled in here.';
}

/** Where the draft's setup came from, in words, and whether it was edited since; `filled` says what was typed when no value of the test was changed. */
export function originWords(origin: SetupOrigin, edited: boolean, filled: string | null = null): string {
	const stood = origin.kind === 'seed' ? seededWords(origin) : null;
	// a seed's own sentence already names the specification and its revision
	if (stood?.startsWith(SEEDED_FROM)) return edited ? `${stood} ${filled ?? 'Edited here since.'}` : stood;
	const mark = seedSaid(origin);
	if (edited && filled && origin.kind !== 'typed') return [`${whenceWords(origin, false)}.`, mark, filled].filter(Boolean).join(' ');
	// a setup seeded and then given another reference says both in that sentence
	if (origin.kind === 'typed' && mark) return mark;
	return mark ? `${whenceWords(origin, edited)}. ${mark}` : whenceWords(origin, edited);
}

function whenceWords(origin: SetupOrigin, edited: boolean): string {
	const whence =
		origin.kind === 'setup'
			? `the saved setup "${origin.name}"`
			: origin.kind === 'run'
				? `run ${origin.run_id || origin.run_uid || ''}`.trim()
				: origin.kind === 'seed'
					? `${origin.fills ? `${origin.fills} ` : ''}seeded from "${origin.object}"`
					: '';
	if (origin.kind === 'typed') return 'New setup, not saved to a file';
	if (edited) return `Setup edited here, after opening ${whence}`;
	return origin.kind === 'seed' ? `Setup with ${whence}` : `Setup from ${whence}`;
}
