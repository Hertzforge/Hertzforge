import { render } from 'svelte/server';
import { describe, expect, it } from 'vitest';
import FrameNotices from '$lib/shell/FrameNotices.svelte';
import Dismiss from '$lib/shell/Dismiss.svelte';
import { keptAt, sameWork } from '$lib/shell/notices';
import { panes } from '$lib/shell/pane/panes.svelte';

const text = (over: { analysis?: object; project?: object; person?: object; workspace?: string; logFills?: boolean }) =>
	render(FrameNotices, {
		props: {
			app: {
				workspace: over.workspace ?? 'specify',
				logFills: over.logFills ?? false,
				analysis: { isOpen: true, status: 'open', opens: 1, attempts: 1, retryInMs: 0, ...over.analysis },
				project: { summary: { title: 'Survey' }, busy: null, error: null, asking: null, lost: null, kept: null, recovery: [], changedFile: null, ...over.project },
				person: { asked: true, changing: false, name: 'Sam', ...over.person }
			} as never
		}
	})
		.body.replace(/<!--.*?-->/g, '')
		.replace(/<[^>]+>/g, ' ')
		.replace(/\s+/g, ' ')
		.trim();

describe('what the frame says', () => {
	it('puts a notice away with the X, named for a screen reader', () => {
		const x = render(Dismiss, { props: { onclick: () => {} } }).body;
		expect(x).toContain('aria-label="Dismiss"');
		expect(x).toContain('<svg');
	});

	it('says nothing while all is well', () => {
		expect(text({})).toBe('');
	});

	it('says what a service gone means and what to do, for as long as it is gone', () => {
		const said = text({ analysis: { isOpen: false, status: 'retrying', retryInMs: 3200 } });
		expect(said).toContain('Survey is still on this screen, but nothing can be computed or saved');
		expect(said).toContain('next in 4 s');
		expect(said).toContain('start Hertzforge again and leave this page open');
	});

	it('says whose unsaved work a copy is, what was done last, and that the file was saved after it', () => {
		const copy = { id: 'a', title: 'Survey', file: '/d/survey.hforge', at: '2026-03-04 12:02 UTC', said: '', by: 'A. Person', last_step: 'Shape Profile' };
		expect(text({ project: { recovery: [copy] } })).toMatch(/newer than \/d\/survey\.hforge\. By A\. Person\. The last step in it: Shape Profile\./);
		expect(text({ project: { recovery: [{ ...copy, file: '' }] } })).toContain('of a project that was never saved');
		const since = text({ project: { recovery: [{ ...copy, saved_since: '2026-03-04 12:30 UTC' }] } });
		expect(since).toContain('The file was saved after this copy was kept, at');
		expect(since).not.toContain('newer than');
	});

	it('says what became of the work when it is back', () => {
		expect(text({ project: { kept: 'Survey' } })).toContain('Survey is as it was');
		const lost = { title: 'Survey', file: '/d/survey.hforge', unsaved: true };
		expect(text({ project: { lost } })).toMatch(/What was not saved is gone.*Open It Again/);
		expect(text({ project: { lost: { ...lost, file: null } } })).toContain('never saved to a file, so it is gone');
		const recovery = ['a', 'b'].map((id) => ({ id, title: `Survey ${id}`, file: '', at: '2026-03-04 12:02 UTC', said: '' }));
		const said = text({ project: { lost, recovery } });
		expect(said).not.toContain('is gone');
		expect(said.match(/Restore the Work From 2026-03-0\d \d\d:\d\d Discard It/g), 'each copy has its own answers').toHaveLength(2);
		expect(said).toContain('Work on Survey b was not saved');
	});

	it('never says an agent\'s changes are the person\'s own', () => {
		const lost = { title: 'Survey', file: '/d/survey.hforge', unsaved: true };
		const copy = { id: 'a', title: 'Survey', file: '/d/survey.hforge', at: '2026-03-04 12:02 UTC', said: '', agent: 'helper' };
		const said = text({ project: { lost, recovery: [copy] } });
		expect(said).toContain('What was not saved is gone');
		expect(said).toMatch(/The agent helper changed Survey and did not save it\..*Restore the Agent's Changes From .* Discard It/);
		const restored = (modified: boolean) => text({ project: { summary: { title: 'Survey', modified }, fromAgent: 'helper' } });
		expect(restored(true)).toContain('The agent helper made changes here that are not saved.');
		expect(restored(false)).toBe('');
	});

	it('shows the latest copy of each project, and counts the older ones', () => {
		const copy = (id: string, file: string, at: string) => ({ id, title: 'Survey', file, at: `2026-03-04 ${at} UTC`, said: '' });
		const recovery = [copy('d', '/d/a.hforge', '12:30'), copy('c', '/d/b.hforge', '12:20'), copy('b', '/d/a.hforge', '12:10'), copy('a', '/d/a.hforge', '12:00')];
		const said = text({ project: { recovery } });
		expect(said.match(/Restore the Work From/g)).toHaveLength(2);
		expect(said).toContain('/d/b.hforge');
		expect(said).not.toContain('12:10');
		expect(said).toContain('2 Older Copies');
		expect(text({ project: { recovery: recovery.slice(0, 2) } })).not.toContain('Older');
	});

	it('offers to put a kept copy off, and says nothing of one put off', () => {
		const copy = { id: 'a', title: 'Survey', file: '/d/survey.hforge', at: '2026-03-04 12:02 UTC', said: '', agent: 'helper' };
		expect(text({ project: { recovery: [copy], putOff: [] } })).toMatch(/Discard It Not Now/);
		expect(text({ project: { recovery: [copy], putOff: ['a'] } })).toBe('');
		const other = { ...copy, id: 'b', file: '/d/other.hforge' };
		expect(text({ project: { recovery: [copy, other], putOff: ['a'] } }).match(/Restore the Agent/g)).toHaveLength(1);
		// one put off takes the older ones of the same work with it, and no one else's
		expect(sameWork([copy, { ...copy, id: 'c' }, other, { ...copy, id: 'd', agent: '' }], copy).map((each) => each.id)).toEqual(['a', 'c']);
	});

	it('says a refusal wherever the project pane is folded, by hand or by itself, and only there', () => {
		const refused = { project: { error: 'No such file.' } };
		for (const workspace of ['signals', 'acquire']) {
			expect(text({ ...refused, workspace }), 'the open pane says it').toBe('');
			panes.set('project', true);
			expect(text({ ...refused, workspace })).toContain('No such file.');
			expect(text({ project: { error: 'No such file.', asking: 'open' }, workspace }), 'the box a file is asked for in says it').toBe('');
			panes.set('project', false);
			panes.tuck('project', 'a run', true);
			expect(text({ ...refused, workspace })).toContain('No such file.');
			panes.tuck('project', 'a run', false);
		}
		expect(text({ ...refused, logFills: true }), 'the Run Log in the pane\'s place').toContain('No such file.');
	});

	it('gives the ways on where the file changed under the project', () => {
		expect(text({ project: { changedFile: { path: '/d/s.hforge', words: 'Another window saved it.' } } })).toMatch(/Another window saved it\. Save As Open Again Save Over It/);
	});

	it('gives the ways on where the format does not hold all of the project', () => {
		expect(text({ project: { changedFile: { path: '/d/s.mat', words: 's.mat would not hold the data index.', without: true } } })).toMatch(/hold the data index\. Save As Save Without It Cancel/);
	});

	it('asks who is there until it is answered', () => {
		expect(text({ person: { asked: false, name: null } })).toMatch(/Who is at the station\?.*Leave Unnamed/);
	});
});

describe('when a copy was kept', () => {
	it('is the time today, and the date with it on another day', () => {
		const at = '2026-03-04T09:05:00';
		expect(keptAt(at, true, new Date(2026, 2, 4, 20))).toBe('09:05');
		expect(keptAt(at, false, new Date(2026, 2, 5, 1))).toBe('at 2026-03-04 09:05');
	});
});

describe('a project an agent saved', () => {
	it('says who saved it, when, and which steps are its own', () => {
		const said = text({ project: { summary: { title: 'Survey', objects: [], saved_by: { agent: 'preparer', at: '2026-03-04 12:02 UTC', steps: 'steps 7 and 8 of Climb Level' } } } });
		expect(said).toMatch(/The agent preparer saved this project at .*Its own: steps 7 and 8 of Climb Level\.$/);
		const objects = ['Life', 'Record'].map((name) => ({ name, brought_from: { file: 'climb.hforge', agent: 'helper' } }));
		expect(text({ project: { summary: { title: 'Survey', objects, saved_by: { agent: 'preparer', at: '2026-03-04 12:02 UTC', steps: '' } } } })).toMatch(/2 objects brought in from climb\.hforge by the agent helper wait for a person: .* Confirm Import is in Specify, under Check and issue\.$/);
		expect(text({ project: { summary: { title: 'Survey', objects: [], saved_by: { agent: '', name: 'A. Person', at: '2026-03-04 12:02 UTC' } } } })).not.toContain('saved this project');
	});
});
