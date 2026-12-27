/**
 * The Model Finder setup as the operator edits it, and its conversion to the protocol's
 * configuration. Numbers are held as numbers; a field that holds none is NaN, which `localErrors`
 * names before anything is sent. The service judges everything else in its dry run, and `keyOf`
 * keys its findings as the editor's own so a field shows both.
 *
 * Each test of the series has a reference: breakpoint tables the service builds a reference from
 * when the setup is checked, or a reference already made (read from a file, taken from the MIMO
 * Random setup, or the one a setup the service holds came with).
 */
import type { MimoBreakpoint, MimoBuildBreakpointsParams, MimoLawChoice, MimoReference } from '$lib/protocol/mimo';
import type { FinderConfig, FinderPlan } from '$lib/protocol/modelFinder';
import type { ChannelRow, ReportItem } from '$lib/protocol/types';
import { defaultModelDraft, identityParams, type IdentityDraft, type IdentityKey } from '../model/model';
import { breakpointsWire, canonical, defaultDrive, rowName, shakerRecord, type DriveSettings } from '../mimo/mimoSetup';
import { defaultRecord, newBreakpoint, type BreakpointDraft, type FieldErrors, type RecordDraft } from '../setup';

export type FinderSection = 'channels' | 'article' | 'tests' | 'levels' | 'record';
export const FINDER_SECTIONS: { id: FinderSection; label: string }[] = [
	{ id: 'channels', label: 'Channels' },
	{ id: 'article', label: 'Article & Setup' },
	{ id: 'tests', label: 'Tests' },
	{ id: 'levels', label: 'Levels' },
	{ id: 'record', label: 'Run Record' }
];

/** The highest ceiling a setup may ask for; past it a person raises it on the applied setup. */
export const SETUP_CEILING_MAX = 75;

export interface FinderTestDraft {
	name: string;
	/** Breakpoint tables, or a reference already made. */
	source: 'profile' | 'held';
	/** One table for every control. */
	same: boolean;
	/** The one table when `same`, under `all`; else a table per control, by channel. */
	tables: Record<string, BreakpointDraft[]>;
	held: { reference: MimoReference; from: string } | null;
	/** The file typed to read a reference from. */
	path: string;
	/** The tables are the ones this screen filled in, and nobody has said they are the test's own. */
	example?: boolean;
}

export interface FinderDraft {
	title: string;
	drives: Record<string, DriveSettings>;
	/** The PSD ceiling of each monitor row that has one, by channel. */
	limits: Record<string, number>;
	article_mass_lb: number;
	estimation: { fs_hz: number; n_pts: number };
	/** Whose lines this screen filled in; not there when they came with a setup. */
	lines_for?: Lines;
	tests: FinderTestDraft[];
	levels: { ceiling_percent: number; ladder_db: number[]; burst_frames: number; growth_cap_db: number; gauge_drop_db: number; exposure_budget_s: number | null };
	identity: IdentityDraft;
	record: RecordDraft;
	/** What a setup read from the service held that this screen does not edit; sent back as it was. */
	carried: { law: MimoLawChoice | null; seed: number | null };
}

export const FLAT_BAND: [number, number] = [20, 1000];

/** The tests a station of one drive or of several runs, whose own default lines the model's are chosen for. */
type Lines = 'one_drive' | 'several_drives';
const linesFor = (drives: number): Lines => (drives > 1 ? 'several_drives' : 'one_drive');
/**
 * With one drive, 1 Hz: Random's and TWR's lines are whole multiples of it, and Mixed Mode's half
 * hertz is read between. With several, half of MIMO Random's spacing. No spacing goes into them all,
 * and a test whose lines fall between the model's is refused where a resonance is narrow. A finer
 * one would make the frame longer, and the protections look once a frame.
 */
const LINES: Record<Lines, FinderDraft['estimation']> = {
	one_drive: { fs_hz: 8192, n_pts: 8192 },
	several_drives: { fs_hz: 12800, n_pts: 16384 }
};

/** Give a setup whose lines nobody typed the ones for this many drives. */
export function fitLines(d: FinderDraft, drives: number): void {
	const [was, now] = [d.lines_for && LINES[d.lines_for], linesFor(drives)];
	if (!drives || !was || now === d.lines_for || d.estimation.fs_hz !== was.fs_hz || d.estimation.n_pts !== was.n_pts) return;
	d.estimation = { ...LINES[now] };
	d.lines_for = now;
}

/** MIMO Random's usual profile, from below to above the 20 to 2000 Hz the test modules start with: their first and last lines are averages over the model's on both sides. */
const finderTable = (): BreakpointDraft[] => [newBreakpoint(10, 'psd', 0.0005), newBreakpoint(80, 'slope', 3), newBreakpoint(500, 'psd', 0.004), newBreakpoint(2050, 'slope', -3)];

export function newTest(name: string, scale = 1): FinderTestDraft {
	const table = finderTable().map((b) => (b.kind === 'psd' ? newBreakpoint(b.freq_hz, 'psd', b.psd_g2_hz * scale) : b));
	return { name, source: 'profile', same: true, tables: { all: table }, held: null, path: '', example: true };
}

const tableText = (t: BreakpointDraft[]) => canonical(breakpointsWire(t));
/** The table this screen filled in before `finderTable`. A draft kept from then is still nobody's own: when the table changes, the one it replaces is added here. */
const earlierTables = (): BreakpointDraft[][] => [[newBreakpoint(20, 'psd', 0.001), newBreakpoint(80, 'slope', 3), newBreakpoint(500, 'psd', 0.004), newBreakpoint(1000, 'slope', -3)]];
/** Whether a test still has the values this screen filled in: an edit of any of them ends that, and so does a person's word. */
export const isExample = (t: FinderTestDraft): boolean => !!t.example && t.source === 'profile' && t.same && [finderTable(), ...earlierTables()].some((f) => tableText(f) === tableText(tableOf(t, 'all')));
/** Whether a drive still has the ceilings this screen filled in. */
export const driveIsExample = (d: Pick<FinderDraft, 'drives'>, channel: number): boolean => !(String(channel) in d.drives);

export function defaultFinderSetup(): FinderDraft {
	return {
		title: 'Article Model',
		drives: {},
		limits: {},
		article_mass_lb: 0,
		estimation: { ...LINES.one_drive },
		lines_for: 'one_drive',
		tests: [newTest('Qualification')],
		levels: { ceiling_percent: SETUP_CEILING_MAX, ladder_db: [-18, -12, -9, -6, -3, 0], burst_frames: 32, growth_cap_db: 3, gauge_drop_db: 10, exposure_budget_s: null },
		identity: defaultModelDraft().identity,
		record: defaultRecord(),
		carried: { law: null, seed: null }
	};
}

/** The climb's settings as they are named now: an older setup has the gauge drop by its older name. */
function namedNow<T extends { gauge_drop_db?: number; limit_gauge_drop_db?: number }>(l: T | undefined): Omit<T, 'limit_gauge_drop_db'> | undefined {
	if (!l) return undefined;
	const { limit_gauge_drop_db: older, ...rest } = l;
	return older === undefined || rest.gauge_drop_db !== undefined ? rest : { ...rest, gauge_drop_db: older };
}

/** A draft kept across a reload, with what an older shell did not write filled in. */
export function mergeFinderSetup(p: Partial<FinderDraft>): FinderDraft {
	const base = defaultFinderSetup();
	return {
		...base,
		...p,
		lines_for: p.lines_for,
		estimation: { ...base.estimation, ...p.estimation },
		levels: { ...base.levels, ...namedNow(p.levels) },
		identity: { ...base.identity, ...p.identity },
		record: { ...base.record, ...p.record },
		carried: { ...base.carried, ...p.carried },
		tests: p.tests?.length ? p.tests.map((t) => ({ ...newTest(t.name), ...t })) : base.tests
	};
}

export interface FinderChannels {
	controls: ChannelRow[];
	/** Monitor rows with a response limit. */
	limits: ChannelRow[];
	monitors: ChannelRow[];
	drives: ChannelRow[];
}

/** The enabled rows by what the Model Finder does with them, in table order. */
export function finderChannels(rows: ChannelRow[], d: Pick<FinderDraft, 'limits'>): FinderChannels {
	const on = rows.filter((r) => r.enabled);
	return {
		controls: on.filter((r) => r.role === 'control'),
		limits: on.filter((r) => r.role === 'monitor' && String(r.index) in d.limits),
		monitors: on.filter((r) => r.role === 'monitor' && !(String(r.index) in d.limits)),
		drives: on.filter((r) => r.role === 'drive')
	};
}

export const driveOf = (d: FinderDraft, channel: number): DriveSettings => d.drives[String(channel)] ?? defaultDrive();

/** Which table of a test shapes a control: the shared one, or its own. */
export const tableKey = (t: FinderTestDraft, channel: number): string => (t.same ? 'all' : String(channel));
export const tableOf = (t: FinderTestDraft, key: string): BreakpointDraft[] => t.tables[key] ?? t.tables.all ?? finderTable();

/** What the service is asked to build a test's reference from, or null when it has one already. */
export function buildParams(d: FinderDraft, t: FinderTestDraft, controls: ChannelRow[]): MimoBuildBreakpointsParams | null {
	if (t.source !== 'profile') return null;
	return {
		grid: { fs_hz: d.estimation.fs_hz, n_pts: d.estimation.n_pts },
		tables: controls.map((r) => ({ label: rowName(r), rows: breakpointsWire(tableOf(t, tableKey(t, r.index))) as MimoBreakpoint[] })),
		unspecified: 'independent'
	};
}

/** The configuration the draft describes, with each test's reference as given (in the tests' order). */
export function toFinderConfig(d: FinderDraft, rows: ChannelRow[], references: MimoReference[]): FinderConfig {
	const ch = finderChannels(rows, d);
	const r = d.record;
	const identity = identityParams(d.identity, ch.drives.map((x) => x.index));
	const spec = { ...(r.document.trim() ? { document: r.document.trim() } : {}), ...(r.clause.trim() ? { clause: r.clause.trim() } : {}) };
	return {
		title: d.title.trim(),
		operator: r.operator,
		article: r.article,
		notes: r.notes,
		...(Object.keys(spec).length ? { specification: spec } : {}),
		record: { streams: r.streams },
		channels: {
			controls: ch.controls.map((x) => ({ channel: x.index })),
			drives: ch.drives.map((x) => {
				const s = driveOf(d, x.index);
				const shaker = shakerRecord(s.shaker_text);
				return { channel: x.index, ceiling_vrms: s.ceiling_vrms, peak_v: s.peak_v, ...(s.abort_vrms !== null ? { abort_vrms: s.abort_vrms } : {}), ...(shaker ? { shaker } : {}), ...(s.moving_mass_lb ? { moving_mass_lb: s.moving_mass_lb } : {}) };
			}),
			limits: ch.limits.map((x) => ({ channel: x.index, ceiling: d.limits[String(x.index)] })),
			...(d.article_mass_lb ? { article_mass_lb: d.article_mass_lb } : {})
		},
		estimation: { ...d.estimation },
		series: d.tests.map((t, k) => ({ name: t.name.trim(), reference: references[k] })),
		...(d.carried.law ? { law: d.carried.law } : {}),
		levels: { ...d.levels, ladder_db: [...d.levels.ladder_db] },
		...(Object.keys(identity).length ? { identity } : {}),
		...(d.carried.seed !== null ? { seed: d.carried.seed } : {})
	};
}

/** The draft as one text: two drafts of the same key ask the service for the same thing. */
export function draftKey(d: FinderDraft, rows: ChannelRow[]): string {
	const controls = finderChannels(rows, d).controls;
	return canonical(toFinderConfig(d, rows, d.tests.map((t) => (buildParams(d, t, controls) ?? t.held?.reference ?? null) as unknown as MimoReference)));
}

/** The draft of a configuration, from the service or a saved setup. Its references stay as they are. */
export function fromFinderConfig(c: FinderConfig, from = 'From the setup the control service holds.'): FinderDraft {
	const base = defaultFinderSetup();
	const i = c.identity ?? {};
	const text = (v: string | null | undefined) => v ?? '';
	return {
		title: c.title,
		drives: Object.fromEntries(c.channels.drives.map((x) => [String(x.channel), { ceiling_vrms: x.ceiling_vrms, peak_v: x.peak_v ?? Math.min(10, 3 * x.ceiling_vrms), abort_vrms: x.abort_vrms ?? null, shaker_text: x.shaker ? JSON.stringify(x.shaker) : '', moving_mass_lb: x.moving_mass_lb ?? 0 }])),
		limits: Object.fromEntries((c.channels.limits ?? []).map((x) => [String(x.channel), x.ceiling])),
		article_mass_lb: c.channels.article_mass_lb ?? 0,
		estimation: { ...c.estimation },
		tests: c.series.map((s) => ({ ...newTest(s.name), source: 'held', held: { reference: s.reference, from } })),
		levels: { ...base.levels, ...namedNow(c.levels), exposure_budget_s: c.levels?.exposure_budget_s ?? null, ladder_db: [...(c.levels?.ladder_db ?? base.levels.ladder_db)] },
		identity: {
			design: text(i.design?.name),
			part_number: text(i.design?.part_number),
			revision: text(i.design?.revision),
			serial: text(i.unit?.serial),
			fixture: text(i.fixture?.name),
			fixture_part: text(i.fixture?.part_number),
			fixture_serial: text(i.fixture?.serial),
			fasteners: text(i.mounting?.fasteners),
			torque: text(i.mounting?.torque),
			orientation: text(i.mounting?.orientation),
			notes: text(i.mounting?.notes),
			gains: Object.fromEntries((i.amplifier_gains ?? []).map((g) => [String(g.channel), g.setting]))
		},
		record: { operator: text(c.operator), article: text(c.article), notes: text(c.notes), document: text(c.specification?.document), clause: text(c.specification?.clause), streams: c.record?.streams ?? true },
		carried: { law: c.law ?? null, seed: c.seed ?? null }
	};
}

// ---------------------------------------------------------------------------------------------
// Findings

const NUMBER = 'Enter a number.';
/** The lines the service measures up to, as a share of the sample rate. */
const BANDWIDTH = 2.56;

/** What the editor can say before anything is sent. */
export function localErrors(d: FinderDraft, rows: ChannelRow[]): FieldErrors {
	const out: FieldErrors = {};
	const add = (k: string, m: string) => (out[k] ??= []).push(m);
	const need = (k: string, v: number | null) => {
		if (v !== null && !Number.isFinite(v)) add(k, NUMBER);
	};
	/** A number, and one that `ok` takes; `why` says what it takes, in the screen's own words. */
	const held = (k: string, v: number | null, ok: (v: number) => boolean, why: string) => {
		if (v !== null) add2(k, !Number.isFinite(v) ? NUMBER : ok(v) ? null : why);
	};
	const add2 = (k: string, m: string | null) => {
		if (m) add(k, m);
	};
	const above0 = (v: number) => v > 0;
	const ch = finderChannels(rows, d);
	if (!d.title.trim()) add('title', 'Give the run a title.');
	if (!ch.controls.length) add('channels', 'Turn on at least one control row in the channel table.');
	if (!ch.drives.length) add('channels', 'Turn on at least one drive row in the channel table.');
	for (const r of ch.drives) {
		const s = driveOf(d, r.index);
		held(`drive.${r.index}.ceiling_vrms`, s.ceiling_vrms, above0, "A drive's ceiling is above 0 V rms.");
		held(`drive.${r.index}.peak_v`, s.peak_v, above0, "A drive's peak is above 0 V.");
		held(`drive.${r.index}.abort_vrms`, s.abort_vrms, above0, 'The abort is above 0 V rms. Tick No Abort for none.');
		if (s.abort_vrms !== null && s.abort_vrms > 0 && s.abort_vrms <= s.ceiling_vrms) add(`drive.${r.index}.abort_vrms`, `The abort must be above the drive's ceiling, ${s.ceiling_vrms} V rms. Raise it, or tick No Abort.`);
		held(`drive.${r.index}.moving_mass_lb`, s.moving_mass_lb, (v) => v >= 0, 'A mass is not below 0.');
		if (s.shaker_text.trim() && !shakerRecord(s.shaker_text)) add(`drive.${r.index}.shaker`, 'The shaker record is not JSON.');
	}
	for (const r of ch.limits) held(`limit.${r.index}.ceiling`, d.limits[String(r.index)], above0, 'A response limit is above 0. Turn it off to measure the gauge with no limit.');
	held('channels.article_mass_lb', d.article_mass_lb, (v) => v >= 0, 'A mass is not below 0.');
	held('estimation.fs_hz', d.estimation.fs_hz, (v) => v >= 256 && v <= 204800, 'The sample rate is from 256 to 204800 Hz.');
	held('estimation.n_pts', d.estimation.n_pts, (v) => v >= 64 && v <= 1048576 && Number.isInteger(Math.log2(v)), 'The frame is a power of two from 64 to 1,048,576 samples, such as 2048 or 4096.');
	if (!d.tests.length) add('series', 'Give at least one test.');
	d.tests.forEach((t, k) => {
		if (!t.name.trim()) add(`series.${k}.name`, 'Name the test.');
		if (t.source === 'held') {
			if (!t.held) add(`series.${k}.reference`, 'Read the reference from a file, or take one from the MIMO Random setup.');
			return;
		}
		for (const key of new Set(ch.controls.map((r) => tableKey(t, r.index)))) {
			const table = tableOf(t, key);
			const at = `series.${k}.table.${key}.profile.breakpoints`;
			table.forEach((b, i) => {
				const before = table[i - 1]?.freq_hz;
				held(`${at}.${i}.freq_hz`, b.freq_hz, (v) => v > 0 && !(v <= before), i && b.freq_hz > 0 ? `Row ${i + 1}: the frequency is above row ${i}'s, ${before} Hz.` : `Row ${i + 1}: the frequency is above 0 Hz.`);
				if (b.kind === 'psd') held(`${at}.${i}.value`, b.psd_g2_hz, above0, `Row ${i + 1}: the PSD is above 0 g²/Hz. To start or end the band elsewhere, change the frequency or remove the row.`);
				else need(`${at}.${i}.value`, b.slope_db_oct);
			});
			if (table.length < 2) add(at, 'A profile has at least two rows.');
			else if (!table.some((b) => b.kind === 'psd')) add(at, 'At least one row gives a PSD in g²/Hz, which the slopes start from.');
		}
	});
	const l = d.levels;
	held('levels.ceiling_percent', l.ceiling_percent, (v) => v > 0 && v <= SETUP_CEILING_MAX, `The ceiling is above 0 and at most ${SETUP_CEILING_MAX}% here. After the setup is applied, a person may set it higher with Set Above ${SETUP_CEILING_MAX}%.`);
	held('levels.burst_frames', l.burst_frames, (v) => Number.isInteger(v) && v >= 8 && v <= 1024, 'A burst is a whole number of frames from 8 to 1024.');
	held('levels.growth_cap_db', l.growth_cap_db, (v) => v >= 0 && v <= 20, 'From 0 to 20 dB.');
	held('levels.gauge_drop_db', l.gauge_drop_db, (v) => v >= 3 && v <= 20, 'From 3 to 20 dB.');
	held('levels.exposure_budget_s', l.exposure_budget_s, above0, 'The budget is above 0 s. Tick Three Times the Plan to leave it to the service.');
	if (!l.ladder_db.length) add('levels.ladder_db', 'Give at least one level.');
	else if (l.ladder_db.some((v) => !Number.isFinite(v))) add('levels.ladder_db', 'Every level is a number of dB, such as -18, -12, -6, 0.');
	else if (l.ladder_db.some((v) => v > 0 || v < -60)) add('levels.ladder_db', 'Levels are from -60 to 0 dB from the ceiling.');
	else if (l.ladder_db.some((v, i) => i > 0 && v <= l.ladder_db[i - 1])) add('levels.ladder_db', 'Each level is above the one before it.');
	const id = d.identity;
	if (!id.design.trim() && !d.record.article.trim()) add('identity.design.name', 'Name the design, here or as the test article on the Run Record tab. The model is named by it.');
	if (!id.fixture.trim() && (id.fixture_part.trim() || id.fixture_serial.trim())) add('identity.fixture.name', 'Name the fixture its part or serial number belongs to.');
	return out;
}

/** Each line of the identity form by where the wire keeps it. */
const IDENTITY_AT: Record<string, IdentityKey> = {
	'design.name': 'design',
	'design.part_number': 'part_number',
	'design.revision': 'revision',
	'unit.serial': 'serial',
	'fixture.name': 'fixture',
	'fixture.part_number': 'fixture_part',
	'fixture.serial': 'fixture_serial',
	'mounting.fasteners': 'fasteners',
	'mounting.torque': 'torque',
	'mounting.orientation': 'orientation',
	'mounting.notes': 'notes'
};

/** The lines of the identity form the errors are about. */
export const identityWrong = (errors: FieldErrors): IdentityKey[] => Object.entries(errors).flatMap(([at, said]) => (said.length && at.startsWith('identity.') ? (IDENTITY_AT[at.slice('identity.'.length)] ?? []) : []));

/** What the setup allows and a person may not mean, each on its field. `plan` is the service's, null until it has made one. */
export function localWarnings(d: FinderDraft, rows: ChannelRow[], plan: FinderPlan | null): FieldErrors {
	const out: FieldErrors = {};
	const add = (k: string, m: string) => (out[k] ??= []).push(m);
	const ch = finderChannels(rows, d);
	const top = d.estimation.fs_hz / BANDWIDTH;
	const last = Math.max(0, ...d.tests.filter((t) => t.source === 'profile').flatMap((t) => ch.controls.map((r) => tableOf(t, tableKey(t, r.index)).at(-1)?.freq_hz ?? 0)));
	if (last > top) add('estimation.fs_hz', `A test goes to ${last} Hz and this sample rate measures only to ${Number(top.toPrecision(5))} Hz, so the part above it is left out. Use ${Math.ceil(last * BANDWIDTH)} Hz or more to keep it.`);
	d.tests.forEach((t, k) => {
		if (isExample(t)) add(`series.${k}.example`, `${t.name || `Test ${k + 1}`} still has example values, which set how hard the article is shaken.`);
	});
	const unset = ch.drives.filter((r) => driveIsExample(d, r.index));
	for (const r of unset) add(`drive.${r.index}.example`, 'These ceilings are examples. Set them for your amplifier and shaker.');
	if (!plan) return out;
	const survey = plan.rows.find((r) => r.part === 'opening_survey_1');
	const levels = plan.rows.filter((r) => r.part === 'level');
	const highest = Math.max(...levels.map((r) => r.response_percent));
	if (survey && levels.length && highest <= survey.response_percent) add('levels.ladder_db', `The highest level is ${percentWords(highest)} of the highest test, no higher than the surveys at ${percentWords(survey.response_percent)}. This climb adds nothing to them. Raise the last level.`);
	const [low, high] = plan.grid.band_hz;
	const rms = Math.max(0, ...plan.series.flatMap((s) => s.control_rms.map((c) => c.rms)));
	const mean = (rms * rms) / Math.max(1, high - low);
	const units = new Set(ch.controls.map((r) => r.units));
	for (const r of ch.limits) {
		const under = 10 * Math.log10(mean / d.limits[String(r.index)]);
		if (units.size === 1 && units.has(r.units) && under >= 30) add(`limit.${r.index}.ceiling`, `This limit is ${under.toFixed(0)} dB under the highest test's average. The surveys may already pass it, or the noise may. Check the value.`);
	}
	return out;
}
export const percentWords = (v: number): string => `${Number(v.toPrecision(2))}%`;

/** A service finding as this screen says it: what the simulator plays is a structure here, whatever its file is called. */
export const findingWords = (item: Pick<ReportItem, 'message'> & { reason?: string }): string => (item.reason === 'plant_unknown' ? item.message.replace(/\bplant\b(?! file)/g, 'structure') : item.message);

/** The editor's key for a service finding: a channel by its number in place of its position in a list. */
export function keyOf(item: Pick<ReportItem, 'field' | 'channel'>, rows: ChannelRow[], d: FinderDraft): string {
	if (!item.field) return item.channel !== undefined && item.channel !== null ? `channel.${item.channel}` : 'setup';
	// the service names the frame's two fields by themselves where it speaks of a grid
	const path = item.field.replace(/^config\.?/, '').replace(/\[(\d+)\]/g, '.$1').replace(/^(grid\.)?(fs_hz|n_pts)$/, 'estimation.$2');
	const m = /^channels\.(controls|drives|limits)\.(\d+)(.*)$/.exec(path);
	if (!m) return path || 'setup';
	const row = finderChannels(rows, d)[m[1] as 'controls' | 'drives' | 'limits'][Number(m[2])];
	return row ? `${m[1].slice(0, -1)}.${row.index}${m[3]}` : path;
}

export function finderSectionOf(key: string): FinderSection {
	if (/^(title|operator|article|notes|specification|record|metadata)(\.|$)/.test(key)) return 'record';
	if (/^identity(\.|$)/.test(key)) return 'article';
	if (/^(series|estimation)(\.|$)/.test(key)) return 'tests';
	if (/^(levels|seed|law)(\.|$)/.test(key)) return 'levels';
	return 'channels';
}

/** The findings under a key, with the key taken off them: what an editor of that part reads. */
export function within(map: FieldErrors, prefix: string): FieldErrors {
	return Object.fromEntries(Object.entries(map).filter(([k]) => k.startsWith(`${prefix}.`)).map(([k, v]) => [k.slice(prefix.length + 1), v]));
}

/** "-18, -12, -6, 0" as levels; anything that is not a number is NaN, which the editor names. */
export function parseLadder(text: string): number[] {
	return text
		.split(/[,;\s]+/)
		.filter((x) => x !== '')
		.map((x) => (/^[+-]?(\d+\.?\d*|\.\d+)$/.test(x) ? Number(x) : NaN));
}
