/**
 * The mock analysis service's project: what the shell needs of the open project under `?mock=1`, kept
 * in memory and answered as the real service answers it. Everything in it is made up, and nothing is
 * computed or written: the object a click shows says so.
 */

import type { DescribedFile, ProjectDetails, ProjectSummary } from '../types';
import { MockError, type MockMethod } from './socket';

const SYSTEMS = ['m-kg-N-s', 'mm-kg-N-s', 'm-kg-N-s (g)', 'in-slinch-lbf-s (g)', 'ft-slug-lbf-s (g)'];
const NO_DETAILS: ProjectDetails = { article: '', part_number: '', serial_number: '', operator: '', notes: '', article_said: '' };

/** The projects the mock's landing page lists: two that open, and one whose file is gone. */
export const MOCK_RECENTS = [
	{ path: '/Projects/Bracket/Bracket Qual.hforge', title: 'Bracket Qual' },
	{ path: '/Projects/Deck/Deck Survey.hforge', title: 'Deck Survey' },
	{ path: '/Volumes/Archive/Plate Modal.hforge', title: 'Plate Modal' }
];

export const said = (d: ProjectDetails): string => [d.article, d.part_number && `part number ${d.part_number}`, d.serial_number && `serial number ${d.serial_number}`].filter(Boolean).join(', ');

export const emptyProject = (title = 'Project'): ProjectSummary => ({ title, file: null, units: null, details: { ...NO_DETAILS }, modified: false, objects: [], tests: [], runs: [], links: [], unresolved: [] });

/** A project as a file of the mock's holds it. */
interface Stored {
	project: ProjectSummary;
	changed_unix: number;
}

const words = (params: Record<string, unknown>, key: string): string => (typeof params[key] === 'string' ? (params[key] as string).trim() : '');

export class MockProject {
	open: ProjectSummary | null = null;
	private readonly files = new Map<string, Stored>();
	private units = SYSTEMS[0];
	/** Work kept from a session that ended without a save, until it is restored or let go. */
	private kept: { id: string; title: string; file: string; at: string; said: string }[] = [];
	/** The page's own name, so that a reload under the same page finds its project. */
	private claimed = new Map<string, ProjectSummary>();
	private page = '';

	constructor(now = Date.now() / 1000) {
		const held = (title: string, over: Partial<ProjectSummary> = {}): ProjectSummary => ({ ...emptyProject(title), ...over });
		this.files.set(MOCK_RECENTS[0].path, { project: held('Bracket Qual', { file: MOCK_RECENTS[0].path, details: this.detailed({ article: 'Bracket', part_number: 'AB-1042', serial_number: '003', operator: 'A. Person' }) }), changed_unix: now - 600 });
		this.files.set(MOCK_RECENTS[1].path, { project: held('Deck Survey', { file: MOCK_RECENTS[1].path }), changed_unix: now - 9 * 86_400 });
		this.kept = [{ id: 'kept-1', title: 'Slip Table Checkout', file: '', at: new Date((now - 86_400) * 1000).toISOString().replace('T', ' ').slice(0, 16) + ' UTC', said: '' }];
	}

	private detailed(given: Partial<ProjectDetails>, was: ProjectDetails = NO_DETAILS): ProjectDetails {
		const d = { ...was, ...given };
		return { ...d, article_said: said(d) };
	}

	/** The open project, or a new one: an import and a run's end make one where there is none. */
	get now(): ProjectSummary {
		return (this.open ??= emptyProject());
	}

	private put(project: ProjectSummary): { project: ProjectSummary } {
		this.open = project;
		if (this.page) this.claimed.set(this.page, project);
		return { project: structuredClone(project) };
	}

	/** The project changed: not saved until it is saved. */
	change(over: Partial<ProjectSummary> = {}): ProjectSummary {
		return this.put({ ...this.now, ...over, modified: true }).project;
	}

	private write(path: string, project: ProjectSummary): ProjectSummary {
		const file = /\.\w+$/.test(path) ? path : `${path}.hforge`;
		const saved = { ...project, file, units: this.units, modified: false };
		this.files.set(file, { project: structuredClone(saved), changed_unix: Date.now() / 1000 });
		return saved;
	}

	describe(path: string): DescribedFile {
		const held = this.files.get(path);
		if (!held) return { path, exists: false, title: null, changed_unix: null, size: null, tests: null, runs: null, problem: 'The file is not there.' };
		const { tests = [], runs = [] } = held.project;
		return { path, exists: true, title: held.project.title, changed_unix: held.changed_unix, size: 1_000_000, tests: tests.length, runs: runs.length + tests.reduce((n, t) => n + t.runs.length, 0), problem: '' };
	}

	readonly methods: Record<string, MockMethod> = {
		'project.claim': (params) => {
			this.page = String(params.session ?? '');
			const held = this.claimed.get(this.page) ?? null;
			this.open = held;
			return { project: held && structuredClone(held) };
		},
		'project.station': (params) => ({ name: params.name }),
		'project.new': (params) => {
			const title = words(params, 'title') || 'Project';
			const project = { ...emptyProject(title), details: this.detailed((params.details ?? {}) as Partial<ProjectDetails>), units: (params.units as string | undefined) ?? null };
			const folder = words(params, 'folder');
			const path = words(params, 'path') || (folder && `${folder.replace(/\/+$/, '')}/${title}.hforge`);
			if (!path) return this.put(project);
			if (this.files.has(path)) throw new MockError('refused', `${folder || path} already has a file named ${title}.hforge. Give the project another name or another folder, or open that file`, 'file_exists', { path });
			return this.put(this.write(path, project));
		},
		'project.set_details': (params) => {
			const details = this.detailed((params.details ?? {}) as Partial<ProjectDetails>, this.now.details);
			return { project: this.change({ details, ...('units' in params ? { units: params.units as string | null } : {}) }) };
		},
		'project.describe': (params) => ({ files: (params.paths as string[]).map((path) => this.describe(path)) }),
		'project.retitle': (params) => ({ project: this.change({ title: words(params, 'title') }) }),
		'project.open': (params) => {
			const path = String(params.path);
			const held = this.files.get(path);
			if (!held) throw new MockError('not_found', `${path}: the file is not there`);
			return this.put(structuredClone(held.project));
		},
		'project.save': (params) => {
			const path = words(params, 'path') || this.now.file;
			if (!path) throw new MockError('bad_request', 'The project has no file yet: give the path to save it at');
			const { project } = this.put(this.write(path, this.now));
			return { path: project.file, project };
		},
		'project.recovery': () => ({ copies: structuredClone(this.kept) }),
		'project.recover': (params) => {
			const copy = this.kept.find((k) => k.id === params.id);
			if (!copy) throw new MockError('not_found', 'That copy is no longer kept');
			this.kept = this.kept.filter((k) => k !== copy);
			return params.action === 'restore' ? { project: this.change({ ...emptyProject(copy.title), file: copy.file || null }) } : {};
		},
		'project.actions': () => ({ table: { kinds: [], rows: [], more: [] } }),
		'project.show': (params) => ({ title: String((params.names as string[] | undefined)?.[0] ?? ''), views: [], note: 'The mock service holds no data to show.' }),
		'project.children': () => ({ kind: 'grid', rows: [], columns: [], cells: [], icons: [], undefined: [] }),
		'project.journal': () => ({ lines: ['# The mock service keeps no journal.'] }),
		'units.system': (params) => {
			if (typeof params.name === 'string') this.units = params.name;
			return { name: this.units, systems: SYSTEMS, length: { unit: 'm', to_si: 1 }, quantities: {} };
		},
		'files.choose': () => {
			throw new MockError('refused', 'The mock service shows no file dialogs; type the path instead.');
		}
	};
}
