import { render } from 'svelte/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import FileBar from '$lib/project/FileBar.svelte';
import ProjectForm from '$lib/project/ProjectForm.svelte';
import ProjectFormBox from '$lib/project/ProjectFormBox.svelte';
import { MOCK_RECENTS, MockProject } from '$lib/protocol/mock/project';
import { RequestError } from '$lib/protocol/client.svelte';
import { MockError } from '$lib/protocol/mock/socket';
import FrameNotices from '$lib/shell/FrameNotices.svelte';
import Awaited from '$lib/shell/Awaited.svelte';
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

	it('has Start Without a Name before what waits, however much that is', () => {
		const { app, page } = opened();
		app.projectTests.waiting = [{ folder: '/data/run-1', screen: 'random', module: 'random', test: null, home: { opened: 'x', id: 'x', file: '/Projects/Other.hforge', title: 'Other' }, page: '', at: '', state: 'waiting' }];
		const html = page();
		expect(html.indexOf('data-testid="run-held"')).toBeGreaterThan(html.indexOf('data-testid="landing-unnamed"'));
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

	it('says the service has gone away, and works once it is back', async () => {
		const { app, at, page, sent } = opened({ ready: false });
		await app.landing.describe();
		expect(sent).toEqual([]);
		let html = page();
		expect(words(html)).toContain('The analysis service is not connected. Projects can be opened once it is back.');
		expect(tag(html, 'landing-open')).toContain('disabled');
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

describe('before the service has said whether a project was open', () => {
	/** The page as it loads: connected, or not yet, and the claim answered when the test says so. */
	function loading({ ready = true } = {}) {
		const w = opened({ ready });
		w.app.project.summary = null;
		w.app.analysis.status = ready ? 'open' : 'connecting';
		w.app.analysis.opens = ready ? 1 : 0;
		// as `start` does before it connects
		w.app.project.expect();
		const claim: { answer?: (project: unknown) => void; fail?: (why: RequestError) => void } = {};
		w.service.methods['project.claim'] = () => new Promise((resolve, reject) => ((claim.answer = (project) => resolve({ project })), (claim.fail = reject)));
		return { ...w, claim };
	}
	const OFFERS = ['landing-new', 'landing-open', 'landing-recent-open', 'landing-unnamed', 'notice-recovery'];

	it('is not the landing page and offers nothing that would take the place of the project', () => {
		for (const ready of [true, false]) {
			const { app, page } = loading({ ready });
			expect([app.landing.shown, app.landing.page]).toEqual([false, 'awaited']);
			const html = page(Awaited);
			for (const id of OFFERS) expect(html, id).not.toContain(id);
			expect(html).not.toContain('<button');
			expect(words(html)).toMatch(ready ? /^Looking for the project of this page\./ : /^The analysis service is starting\./);
			const bar = page(FileBar);
			for (const id of ['project-new', 'project-open', 'project-import']) expect(tag(bar, id), id).toMatch(/ disabled(?=[ =>])/);
		}
	});

	it('sends nothing that starts, opens or fills a project, however it is asked for, and says why', async () => {
		const { app, verbs } = loading();
		void app.project.connected();
		await vi.waitFor(() => expect(verbs()).toEqual(['project.claim']));
		for (const what of ['new', 'open', 'import'] as const) await app.project.fileAct(what);
		app.project.showForm('new');
		await app.project.open(MOCK_RECENTS[0].path);
		await app.project.create(given());
		await app.project.newProject();
		await app.project.restore('a');
		await app.project.dropFiles([new File(['x'], 'a.hforge')]);
		void app.project.addRun('/data/run');
		expect([verbs(), app.project.form, app.project.asking]).toEqual([['project.claim'], null, null]);
		expect(app.project.error).toMatch(/^The project of this page is still being brought back, and nothing can be opened in its place/);
	});

	it('becomes the landing page once the claim says there is none', async () => {
		const { app, claim, service } = loading();
		const done = app.project.connected();
		await vi.waitFor(() => expect(claim.answer).toBeDefined());
		expect(app.landing.page).toBe('awaited');
		// the empty project a page starts with may be refused: that there was none has been said all the same
		service.methods['project.new'] = () => { throw new MockError('refused', 'no'); };
		claim.answer!(null);
		await done;
		expect([app.project.summary, app.project.bringing, app.landing.page]).toEqual([null, null, 'landing']);
	});

	it('gives way to the project that comes back, unsaved work with it', async () => {
		const { app, claim, service, verbs } = loading();
		const done = app.project.connected();
		await vi.waitFor(() => expect(claim.answer).toBeDefined());
		claim.answer!({ ...service.now, title: 'Bracket', modified: true, objects: [{ name: 'H', kind: 'time_history' }] });
		await done;
		expect([app.landing.page, app.project.summary?.title, app.project.summary?.modified]).toEqual([null, 'Bracket', true]);
		expect(verbs()).not.toContain('project.new');
	});

	it('takes a claim that got no answer for no answer: it starts no project, and asks again', async () => {
		const { app, claim, verbs } = loading();
		void app.project.connected();
		await vi.waitFor(() => expect(claim.fail).toBeDefined());
		// a service that was silent is asked again on the same connection
		claim.fail!(new RequestError('timeout', 'no response', 'project.claim'));
		await vi.waitFor(() => expect(verbs()).toEqual(['project.claim', 'project.claim']));
		expect(app.landing.page).toBe('awaited');
		// and one whose connection broke, on the next
		claim.fail!(new RequestError('disconnected', 'gone', 'project.claim'));
		await new Promise((resolve) => setTimeout(resolve));
		expect([app.landing.page, app.project.bringing !== null, verbs().length]).toEqual(['awaited', true, 2]);
		app.analysis.opens += 1;
		void app.project.connected();
		await vi.waitFor(() => expect(verbs()).toEqual(['project.claim', 'project.claim', 'project.claim']));
	});

	it('keeps the project a page still shows when a claim gets no answer', async () => {
		const { app, claim, service } = loading();
		app.project.summary = { ...service.now, title: 'Bracket', modified: true };
		const done = app.project.connected();
		await vi.waitFor(() => expect(claim.fail).toBeDefined());
		claim.fail!(new RequestError('disconnected', 'gone', 'project.claim'));
		await done;
		expect([app.project.summary?.title, app.project.lost]).toEqual(['Bracket', null]);
	});

	it('has one notice of it: what the frame says of the project brought back, this page does not say again', async () => {
		const { app, page } = loading();
		const both = () => [words(page(Awaited)), words(page(FrameNotices))];
		void app.project.connected();
		expect(both()).toEqual(['Looking for the project of this page.', '']);
		(app.project as unknown as { claim: unknown }).claim = { title: 'Survey', doing: 'Import', unsaved: true, waited: 25 };
		const [here, frame] = both();
		expect(here).toBe('');
		expect(frame).toMatch(/^Survey is being brought back\. .* Go On Without It$/);
	});

	it('leaves the test screens within reach of a service that does not answer', () => {
		const { app, page } = loading({ ready: false });
		app.analysis.attempts = 3;
		const html = page(Awaited);
		expect(html.match(/<button/g)).toHaveLength(1);
		expect(words(html)).toMatch(/is not answering\..* Go to Acquire &amp; Control$/);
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
