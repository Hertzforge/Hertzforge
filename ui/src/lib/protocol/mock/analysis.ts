/**
 * Mock analysis service: the hello, an empty catalog, the open project as the shell shows it
 * (`MockProject`), and table files kept in memory by path. Nothing is computed, so `?mock=1`
 * demonstrates the project, the tests and the control mock, and no analysis. A table saved here
 * opens again from the same path for as long as the page is open.
 */

import type { Catalog } from '../types';
import { MockProject } from './project';
import { MockError, type MockServer } from './socket';

type Cell = number | string | boolean | null;

interface StoredTable {
	kind: string;
	table_kind: string | null;
	columns: string[];
	rows: Cell[][];
	x_unit?: string;
	y_unit?: string;
	/** A channel table saved as the control service's rows, and its control loops. */
	channels?: unknown[];
	environments?: unknown;
}

const SUFFIXES = ['.hforge', '.csv', '.tsv', '.txt', '.xlsx'];

/** A path as the service writes it: `.hforge` added when there is no suffix; another suffix refused. */
function tablePath(raw: unknown): string {
	if (typeof raw !== 'string' || !raw.trim()) throw new MockError('bad_request', "Give the file's path on the analysis service's machine.");
	const path = raw.trim();
	const name = path.split(/[\\/]/).pop() ?? path;
	if (!name.includes('.')) return `${path}.hforge`;
	if (!SUFFIXES.some((s) => name.toLowerCase().endsWith(s))) throw new MockError('refused', `${name}: a table file is .hforge, .csv, .tsv, .txt or .xlsx`);
	return path;
}

const kindWords = (kind: string) => (kind === 'channels' ? 'a channel table' : 'a breakpoint table');

/** Each breakpoint table's name in a message, as the service says it. */
const TABLE_KIND_WORDS: Record<string, string> = {
	random_profile: 'a random profile',
	sine_profile: 'a sine profile',
	sine_limit: 'a sine limit',
	srs_target: 'an SRS target',
	limit: 'a limit',
	drive_gain: 'a drive gain',
	mixed_tones: 'a tones table',
	mixed_bands: 'a narrowbands table'
};
const tableKindWords = (k: string) => TABLE_KIND_WORDS[k] ?? `a ${k.replace(/_/g, ' ')}`;

/** `outcome`: how the run recorded in a folder ended, which the page has of the mock control service. */
export function createAnalysisServer(outcome?: (folder: string) => string | null, claimMs = 0): MockServer {
	const files = new Map<string, StoredTable>();
	/** The project's channel tables by name, as the control service's rows and their control loops. */
	const projectTables = new Map<string, { channels: unknown[]; environments: unknown }>();
	const project = new MockProject(undefined, outcome);
	return {
		hello: { type: 'hello', protocol: 'sds/1', service: 'analysis', version: '0.1.0-mock' },
		methods: {
			...project.methods,
			'project.claim': async (params, conn) => {
				if (claimMs) await new Promise((done) => setTimeout(done, claimMs));
				return project.methods['project.claim'](params, conn);
			},
			'catalog.list': (): Catalog => ({ operations: [] }),
			// where runs are kept, as the service resolves it; the mock deletes nothing
			'runs.data_folder': () => ({ path: '~/Hertzforge_Data', source: 'default', exists: true, writable: true }),
			'runs.delete': (params) => {
				throw new MockError('refused', `${String(params.folder)} is not inside the data folder ~/Hertzforge_Data; only a run in the data folder is deleted here`);
			},
			'tables.save': (params) => {
				const path = tablePath(params.path);
				const kind = String(params.kind);
				if (kind !== 'channels' && kind !== 'breakpoints') throw new MockError('bad_request', 'tables.save "kind" is one of channels, breakpoints');
				if (kind === 'channels' && Array.isArray(params.channels)) {
					// The control rows as given: the real service maps them onto the file's columns and back.
					files.set(path, { kind, table_kind: null, columns: [], rows: [], channels: structuredClone(params.channels), environments: structuredClone(params.environments ?? {}) });
					return { path };
				}
				const columns = params.columns as string[];
				const rows = params.rows as Cell[][];
				if (!Array.isArray(columns) || !Array.isArray(rows) || rows.some((r) => !Array.isArray(r) || r.length !== columns.length)) {
					throw new MockError('bad_request', 'tables.save takes columns and rows of one value per column');
				}
				const stored: StoredTable = { kind, table_kind: (params.table_kind as string | undefined) ?? null, columns: [...columns], rows: structuredClone(rows) };
				if (typeof params.x_unit === 'string') stored.x_unit = params.x_unit;
				if (typeof params.y_unit === 'string') stored.y_unit = params.y_unit;
				files.set(path, stored);
				return { path };
			},
			// the project as the channel table's home: kept in memory, the rows as given
			'project.channel_table': (params) => {
				const names = [...projectTables.keys()];
				const name = typeof params.name === 'string' ? params.name : names.length === 1 ? names[0] : null;
				if (name === null && names.length > 1) throw new MockError('refused', `the project holds ${names.length} channel tables (${names.join(', ')}); name one`);
				if (name === null) throw new MockError('not_found', 'the project holds no channel table');
				const held = projectTables.get(name);
				if (!held) throw new MockError('not_found', `the project has no object named '${name}'`);
				return { name, channels: structuredClone(held.channels), tables: names, environments: structuredClone(held.environments), warnings: [] };
			},
			'project.put_channel_table': (params) => {
				const name = typeof params.name === 'string' ? params.name.trim() : '';
				if (!name) throw new MockError('bad_request', 'project.put_channel_table needs "name", an object\'s name');
				if (!Array.isArray(params.channels)) throw new MockError('bad_request', "project.put_channel_table: a channel table's \"channels\" is a list of rows");
				if (projectTables.has(name) && params.replace !== true) throw new MockError('refused', `the project already holds an object named '${name}'; choose another name or replace a channel table`);
				const environments = params.environments ?? projectTables.get(name)?.environments ?? {};
				projectTables.set(name, { channels: structuredClone(params.channels), environments: structuredClone(environments) });
				return { name, project: project.change() };
			},
			'tables.load': (params) => {
				const path = tablePath(params.path);
				const found = files.get(path);
				if (!found) throw new MockError('not_found', `no file at ${path}`);
				const name = path.split(/[\\/]/).pop();
				if (found.kind !== params.kind) throw new MockError('refused', `${name} holds ${kindWords(found.kind)}, not ${kindWords(String(params.kind))}`);
				if (params.table_kind && found.table_kind && params.table_kind !== found.table_kind) {
					throw new MockError('refused', `${name} holds ${tableKindWords(found.table_kind)}, not ${tableKindWords(String(params.table_kind))}`);
				}
				const out: StoredTable & { warnings: string[] } = { ...structuredClone(found), warnings: [] };
				// units the file does not say are the ones it is opened into
				if (found.kind === 'breakpoints') {
					if (out.x_unit === undefined && typeof params.x_unit === 'string') out.x_unit = params.x_unit;
					if (out.y_unit === undefined && typeof params.y_unit === 'string') out.y_unit = params.y_unit;
				}
				return out;
			}
		}
	};
}
