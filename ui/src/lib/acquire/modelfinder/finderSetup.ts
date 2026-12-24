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
import type { FinderConfig } from '$lib/protocol/modelFinder';
import type { ChannelRow, ReportItem } from '$lib/protocol/types';
import { defaultModelDraft, identityParams, type IdentityDraft } from '../mimo/mimoModel';
import { breakpointsWire, canonical, defaultDrive, defaultTable, rowName, shakerRecord, type DriveSettings } from '../mimo/mimoSetup';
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
}

export interface FinderDraft {
	title: string;
	drives: Record<string, DriveSettings>;
	/** The PSD ceiling of each monitor row that has one, by channel. */
	limits: Record<string, number>;
	article_mass_lb: number;
	estimation: { fs_hz: number; n_pts: number };
	tests: FinderTestDraft[];
	levels: { ceiling_percent: number; ladder_db: number[]; burst_frames: number; growth_cap_db: number; exposure_budget_s: number | null };
	identity: IdentityDraft;
	record: RecordDraft;
	/** What a setup read from the service held that this screen does not edit; sent back as it was. */
	carried: { law: MimoLawChoice | null; seed: number | null };
}

export const FLAT_BAND: [number, number] = [20, 1000];

export function newTest(name: string, scale = 1): FinderTestDraft {
	const table = defaultTable().map((b) => (b.kind === 'psd' ? newBreakpoint(b.freq_hz, 'psd', b.psd_g2_hz * scale) : b));
	return { name, source: 'profile', same: true, tables: { all: table }, held: null, path: '' };
}

export function defaultFinderSetup(): FinderDraft {
	return {
		title: 'Article Model',
		drives: {},
		limits: {},
		article_mass_lb: 0,
		estimation: { fs_hz: 4096, n_pts: 4096 },
		tests: [newTest('Qualification')],
		levels: { ceiling_percent: SETUP_CEILING_MAX, ladder_db: [-18, -12, -9, -6, -3, 0], burst_frames: 32, growth_cap_db: 3, exposure_budget_s: null },
		identity: defaultModelDraft().identity,
		record: defaultRecord(),
		carried: { law: null, seed: null }
	};
}

/** A draft kept across a reload, with what an older shell did not write filled in. */
export function mergeFinderSetup(p: Partial<FinderDraft>): FinderDraft {
	const base = defaultFinderSetup();
	return {
		...base,
		...p,
		estimation: { ...base.estimation, ...p.estimation },
		levels: { ...base.levels, ...p.levels },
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
export const tableOf = (t: FinderTestDraft, key: string): BreakpointDraft[] => t.tables[key] ?? t.tables.all ?? defaultTable();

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
		levels: { ...base.levels, ...c.levels, exposure_budget_s: c.levels?.exposure_budget_s ?? null, ladder_db: [...(c.levels?.ladder_db ?? base.levels.ladder_db)] },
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

/** What the editor can say before anything is sent. */
export function localErrors(d: FinderDraft, rows: ChannelRow[]): FieldErrors {
	const out: FieldErrors = {};
	const add = (k: string, m: string) => (out[k] ??= []).push(m);
	const need = (k: string, v: number | null) => {
		if (v !== null && !Number.isFinite(v)) add(k, NUMBER);
	};
	const ch = finderChannels(rows, d);
	if (!d.title.trim()) add('title', 'Give the run a title.');
	if (!ch.controls.length) add('channels', 'Turn on at least one control row in the channel table.');
	if (!ch.drives.length) add('channels', 'Turn on at least one drive row in the channel table.');
	for (const r of ch.drives) {
		const s = driveOf(d, r.index);
		need(`drive.${r.index}.ceiling_vrms`, s.ceiling_vrms);
		need(`drive.${r.index}.peak_v`, s.peak_v);
		need(`drive.${r.index}.abort_vrms`, s.abort_vrms);
		need(`drive.${r.index}.moving_mass_lb`, s.moving_mass_lb);
		if (s.shaker_text.trim() && !shakerRecord(s.shaker_text)) add(`drive.${r.index}.shaker`, 'The shaker record is not JSON.');
	}
	for (const r of ch.limits) need(`limit.${r.index}.ceiling`, d.limits[String(r.index)]);
	need('channels.article_mass_lb', d.article_mass_lb);
	need('estimation.fs_hz', d.estimation.fs_hz);
	need('estimation.n_pts', d.estimation.n_pts);
	if (!d.tests.length) add('series', 'Give at least one test.');
	d.tests.forEach((t, k) => {
		if (!t.name.trim()) add(`series.${k}.name`, 'Name the test.');
		if (t.source === 'held') {
			if (!t.held) add(`series.${k}.reference`, 'Read the reference from a file, or take one from the MIMO Random setup.');
			return;
		}
		for (const key of new Set(ch.controls.map((r) => tableKey(t, r.index)))) {
			tableOf(t, key).forEach((b, i) => {
				need(`series.${k}.table.${key}.profile.breakpoints.${i}.freq_hz`, b.freq_hz);
				need(`series.${k}.table.${key}.profile.breakpoints.${i}.value`, b.kind === 'psd' ? b.psd_g2_hz : b.slope_db_oct);
			});
		}
	});
	const l = d.levels;
	need('levels.ceiling_percent', l.ceiling_percent);
	need('levels.burst_frames', l.burst_frames);
	need('levels.growth_cap_db', l.growth_cap_db);
	need('levels.exposure_budget_s', l.exposure_budget_s);
	if (!l.ladder_db.length) add('levels.ladder_db', 'Give at least one level.');
	else if (l.ladder_db.some((v) => !Number.isFinite(v))) add('levels.ladder_db', 'Every level is a number of dB under the ceiling.');
	const id = d.identity;
	if (!id.design.trim() && !d.record.article.trim()) add('identity.design.name', 'Name the design, here or as the test article on the Run Record tab.');
	if (!id.fixture.trim() && (id.fixture_part.trim() || id.fixture_serial.trim())) add('identity.fixture.name', 'Name the fixture its part or serial number belongs to.');
	return out;
}

/** The editor's key for a service finding: a channel by its number in place of its position in a list. */
export function keyOf(item: Pick<ReportItem, 'field' | 'channel'>, rows: ChannelRow[], d: FinderDraft): string {
	if (!item.field) return item.channel !== undefined && item.channel !== null ? `channel.${item.channel}` : 'setup';
	const path = item.field.replace(/^config\.?/, '').replace(/\[(\d+)\]/g, '.$1');
	const m = /^channels\.(controls|drives|limits)\.(\d+)(.*)$/.exec(path);
	if (!m) return path || 'setup';
	const row = finderChannels(rows, d)[m[1] as 'controls' | 'drives' | 'limits'][Number(m[2])];
	return row ? `${m[1].slice(0, -1)}.${row.index}${m[3]}` : path;
}

export function finderSectionOf(key: string): FinderSection {
	if (/^(operator|article|notes|specification|record)(\.|$)/.test(key)) return 'record';
	if (/^(title|identity)(\.|$)/.test(key)) return 'article';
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
