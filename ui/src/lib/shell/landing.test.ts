import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ProjectForm from '$lib/project/ProjectForm.svelte';
import ProjectFormBox from '$lib/project/ProjectFormBox.svelte';
import { MOCK_RECENTS, MockProject } from '$lib/protocol/mock/project';
import { RequestError } from '$lib/protocol/client.svelte';
import type { MockError } from '$lib/protocol/mock/socket';
import FrameNotices from '$lib/shell/FrameNotices.svelte';
import Landing from '$lib/shell/Landing.svelte';
import { readConfig } from '$lib/app/config';
import { LandingState, startsAtLanding } from '$lib/app/landing.svelte';
import { AppState, type ProjectGiven } from '$lib/app/state.svelte';

/** An app on the mock service's project, its landing page shown, with every request it sends. */
function opened({ ready = true, live = null as string | null } = {}) {
	const app = new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
	const service = new MockProject();
	const sent: { method: string; params: Record<string, unknown> }[] = [];
	const at = { ready, live };
	(app.analysis as unknown as { request: unknown }).request = async (method: string, params: Record<string, unknown> = {}) => {
		sent.push({ method, params });
		const answer = service.methods[method];
		if (!answer) throw new Error(`no ${method}`);
		try {
			return await answer(params, null as never);
		} catch (e) {
			const refused = e as MockError;
			throw new RequestError(refused.code as never, refused.message, method, refused.reason as never, refused.detail);
		}
	};
	Object.defineProperty(app.analysis, 'isOpen', { get: () => at.ready });
	vi.spyOn(app.tests, 'live', 'get').mockImplementation(() => at.live as never);
	(app as unknown as { landing: LandingState }).landing = new LandingState(app, true);
	app.project.summary = service.now;
	app.project.recent = MOCK_RECENTS;
	const page = (it: unknown = Landing, props: object = {}) => render(it as never, { props: { app, ...props } as never }).body.replace(/<!--[^]*?-->/g, '');
	const verbs = () => sent.map((s) => s.method).filter((m) => m !== 'project.actions' && m !== 'project.journal');
	return { app, service, sent, at, page, verbs };
}

const given = (over: Partial<ProjectGiven> = {}): ProjectGiven => ({ title: 'Bracket', folder: '', units: null, details: { article: '', part_number: '', serial_number: '', operator: '', notes: '' }, ...over });
const words = (html: string) => html.replace(/<style[^]*?<\/style>/g, '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').trim();
const tag = (html: string, id: string) => html.match(new RegExp(`<[a-z]+[^>]*data-testid="${id}"[^>]*>`))?.[0] ?? '';

afterEach(() => vi.restoreAllMocks());

describe('when the window opens on the landing page', () => {
	const plain = readConfig('');
	it.each([
		['an address that names nothing', plain, '', true],
		['one that names no package there is', plain, '#nowhere', true],
		['one that names a package', plain, '#acquire', false],
		['one that names a test in it', plain, '#acquire/sine', false],
		['the Simulate frame', { ...plain, embed: 'simulate' }, '', false],
		['a display window', { ...plain, popout: 'signals' }, '', false],
		['the run log alone', { ...plain, runLog: true }, '', false],
		['no page at all', plain, null, false]
	])('%s', (_what, config, hash, shown) => {
		expect(startsAtLanding(config as never, hash)).toBe(shown);
	});

	it('gives way to a live run, to a project that holds something, and to the first choice made', () => {
		const { app, at } = opened();
		expect(app.landing.shown).toBe(true);
		at.live = 'sine';
		expect(app.landing.shown).toBe(false);
		at.live = null;
		app.project.summary = { ...app.project.summary!, objects: [{ name: 'H', kind: 'time_history' }] as never };
		expect(app.landing.shown).toBe(false);
		app.project.summary = { ...app.project.summary!, objects: [] };
		expect(app.landing.shown).toBe(true);
		app.go('acquire');
		expect(app.landing.shown).toBe(false);
	});
});

describe('the landing page', () => {
	it('says what each project opened lately is now, and lets one whose file is gone be taken off', async () => {
		const { app, page } = opened();
		await app.landing.describe();
		const html = page();
		const said = words(html);
		expect(said).toMatch(/New Project Open Project Recent Bracket Qual .*Deck Survey .*Plate Modal/);
		expect(said).toMatch(/0 tests, 0 runs/);
		expect(said).toMatch(/Plate Modal \/Volumes\/Archive The file is not there\. Take Off the List/);
		expect(html.match(/data-testid="landing-forget"/g)).toHaveLength(1);
		expect(html.match(/data-testid="landing-recent-open"/g)).toHaveLength(3);
		expect(html.match(/<button[^>]*disabled[^>]*data-testid="landing-recent-open"/g)).toHaveLength(1);
		app.project.forget(MOCK_RECENTS[2].path);
		expect(words(page())).not.toContain('Plate Modal');
	});

	it('says the service is not ready, offers what works without it, and works once it is', async () => {
		const { app, at, page, sent } = opened({ ready: false });
		await app.landing.describe();
		expect(sent).toEqual([]);
		let html = page();
		expect(words(html)).toContain('The analysis service is starting. Projects can be opened once it is ready.');
		expect(tag(html, 'landing-open')).toContain('disabled');
		expect(tag(html, 'landing-new')).not.toContain('disabled');
		expect(tag(html, 'landing-unnamed')).not.toContain('disabled');
		at.ready = true;
		html = page();
		expect(html).not.toContain('landing-waits');
		expect(tag(html, 'landing-open')).not.toContain('disabled');
	});

	it('offers the work a session left unsaved, once, and not over the packages as well', () => {
		const { app, page } = opened();
		app.project.recovery = [{ id: 'a', title: 'Slip Table Checkout', file: '', at: '2026-03-04 12:02 UTC', said: '' }] as never;
		expect(words(page())).toMatch(/Work on Slip Table Checkout was not saved\..*Restore the Work From .* Discard It/);
		expect(words(page(FrameNotices))).toBe('');
		app.landing.leave();
		expect(words(page(FrameNotices))).toContain('Work on Slip Table Checkout was not saved.');
	});

	it('is left by an open that worked and stays with the reason of one that did not', async () => {
		const { app, page } = opened();
		await app.project.open('/Volumes/Archive/Plate Modal.hforge');
		expect(app.landing.shown).toBe(true);
		expect(words(page())).toMatch(/That did not go through\. .*the file is not there\./);
		await app.project.open(MOCK_RECENTS[0].path);
		expect([app.landing.shown, app.project.summary?.title]).toEqual([false, 'Bracket Qual']);
		// an empty one in its place later is worked on, not chosen
		await app.project.newProject();
		expect([app.landing.shown, app.project.empty]).toEqual([false, true]);
	});
});

describe('a new project', () => {
	it('is asked for by File > New with the same form, over the packages', async () => {
		const { app, page, verbs } = opened();
		app.landing.leave();
		await app.project.fileAct('new');
		expect(verbs()).toEqual([]);
		const html = page(ProjectFormBox);
		expect(html).toContain('role="dialog"');
		expect(words(html)).toMatch(/^New Project Name .*Save In .*Test Article optional .*Station optional .*Cancel Create Project$/);
	});

	it('is made with what was given and its file at once, and signs for who started it', async () => {
		const { app, sent } = opened();
		const details = { article: 'Bracket', part_number: 'AB-1', serial_number: '', operator: 'A. Person', notes: '' };
		app.project.showForm('new');
		expect(await app.project.create(given({ title: ' Bracket Qual ', folder: '/New', units: 'mm-kg-N-s', details }))).toBe(true);
		expect(sent.find((s) => s.method === 'project.new')?.params).toEqual({ title: 'Bracket Qual', details, units: 'mm-kg-N-s', folder: '/New' });
		expect(app.project.summary?.file).toBe('/New/Bracket Qual.hforge');
		expect([app.landing.shown, app.project.form, app.person.name, app.units.name]).toEqual([false, null, 'A. Person', 'mm-kg-N-s']);
		expect(app.project.recent[0].path).toBe('/New/Bracket Qual.hforge');
	});

	it('says a file is there already in the form, which keeps what was typed and offers to open it', async () => {
		const { app, page } = opened();
		app.project.showForm('new');
		expect(await app.project.create(given({ title: 'Bracket Qual', folder: '/Projects/Bracket' }))).toBe(false);
		expect(app.project.formRefused?.taken).toBe(MOCK_RECENTS[0].path);
		expect([app.project.form, app.project.error, app.landing.shown]).toEqual(['new', null, true]);
		expect(words(page())).toMatch(/already has a file named Bracket Qual\.hforge.* Open That File/);
	});

	it('changes its details later, and only what this form holds', async () => {
		const { app, page, sent } = opened();
		await app.project.open(MOCK_RECENTS[0].path);
		app.project.showForm('details');
		const html = page(ProjectForm, { kind: 'details' });
		expect(html).toContain('value="AB-1042"');
		expect(html).not.toContain('project-form-folder');
		await app.project.setDetails(given({ title: 'Bracket Qual 2', details: { article: 'Plate', part_number: '', serial_number: '', operator: '', notes: 'n' } }));
		expect([app.project.summary?.title, app.project.summary?.details?.article_said, app.project.form]).toEqual(['Bracket Qual 2', 'Plate', null]);
		expect(sent.filter((s) => s.method === 'project.new')).toEqual([]);
	});
});

describe('a project nobody named', () => {
	it('is asked for its name by the first save, which then writes the file', async () => {
		const { app, verbs } = opened();
		app.landing.leave();
		await app.project.fileAct('save');
		expect([app.project.form, verbs()]).toEqual(['name', []]);
		// a file that is there is not written over
		expect(await app.project.nameAndSave('Bracket Qual', '/Projects/Bracket')).toBe(false);
		expect(app.project.formRefused?.taken).toBe(MOCK_RECENTS[0].path);
		expect(verbs()).toEqual(['project.describe']);
		expect(await app.project.nameAndSave('Checkout', '/New')).toBe(true);
		expect([app.project.summary?.title, app.project.summary?.file, app.project.form]).toEqual(['Checkout', '/New/Checkout.hforge', null]);
		// named, it saves as any other
		await app.project.fileAct('save');
		expect(app.project.form).toBeNull();
	});

	it('is asked for it once after its first run, and never over a live one', async () => {
		const { app, at, page } = opened();
		app.landing.leave();
		app.person.name = '';
		app.project.runEnded();
		expect(words(page(FrameNotices))).toMatch(/^This project has no name yet\. .* Name It Not Now$/);
		at.live = 'random';
		expect(words(page(FrameNotices))).toBe('');
		at.live = null;
		app.project.askName = false;
		app.project.runEnded();
		expect(app.project.askName).toBe(false);
	});

	it('keeps a save asked for during a run until the run has ended', () => {
		const { app, at } = opened();
		at.live = 'random';
		void app.project.fileAct('save');
		expect([app.project.form, app.project.error]).toEqual([null, expect.stringMatching(/once the run has ended/)]);
		at.live = null;
		app.project.runEnded();
		expect([app.project.form, app.project.error]).toEqual(['name', null]);
	});

	it('shows no form at all over a live run', () => {
		const { app, at } = opened();
		at.live = 'sine';
		for (const form of ['new', 'details', 'name'] as const) {
			app.project.showForm(form);
			expect(app.project.form).toBeNull();
		}
	});
});

describe('who is at the station', () => {
	it('is not asked on the landing page, nor where the project names its operator', async () => {
		const { app, page } = opened();
		app.person.name = null;
		expect(words(page(FrameNotices))).toBe('');
		app.landing.leave();
		expect(words(page(FrameNotices))).toContain('Who is at the station?');
		await app.project.open(MOCK_RECENTS[0].path);
		expect(words(page(FrameNotices))).toBe('');
		app.person.changing = true;
		expect(words(page(FrameNotices))).toContain('Who is at the station?');
	});
});
