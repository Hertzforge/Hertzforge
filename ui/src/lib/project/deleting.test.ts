import { afterEach, describe, expect, it, vi } from 'vitest';
import { ProjectState, type AppState } from '$lib/app/state.svelte';
import { RequestError } from '$lib/protocol/client.svelte';
import { asking } from '$lib/shell/ask.svelte';

function state(answers: Record<string, () => unknown>) {
	const request = vi.fn(async (method: string) => answers[method]());
	const app = { analysis: { request, on: vi.fn() }, analyze: { selectProject: vi.fn(), showSelection: vi.fn() }, report: { leave: vi.fn() }, workspace: 'signals' };
	const project = new ProjectState(app as unknown as AppState);
	project.apply = vi.fn();
	project.summary = { title: 'Life', file: null, modified: false, objects: [{ name: 'Revision B' }], groups: [] } as unknown as ProjectState['summary'];
	project.selection = { ...project.selection, objects: ['Revision B'] };
	return { project, sent: () => request.mock.calls.map(([method]) => method) };
}

const refuse = (words: string) => () => {
	throw new RequestError('refused', words, 'project.rests_on');
};

afterEach(() => {
	asking.answer(false);
	asking.shown = false;
});

describe('deleting an object', () => {
	it('says what cannot be deleted in place of asking, and sends no deletion', async () => {
		asking.shown = true;
		const { project, sent } = state({ 'project.rests_on': refuse('it stays with its issue') });
		expect(await project.removeSelected()).toBe(false);
		expect(sent()).toEqual(['project.rests_on']);
		expect(asking.question).toMatchObject({ text: 'it stays with its issue', ok: null });
		expect(project.error).toBeNull();
	});

	it('says a refusal that comes after the question in the same box', async () => {
		asking.shown = true;
		const { project, sent } = state({ 'project.rests_on': () => ({ rests: [{ name: 'Revision B', on: ['step 3 reads it'] }], said: '' }), 'project.remove': refuse('it was not removed') });
		const deleting = project.removeSelected();
		await vi.waitFor(() => expect(asking.question?.text).toContain('step 3 reads it'));
		asking.answer(true);
		expect(await deleting).toBe(false);
		expect(sent()).toEqual(['project.rests_on', 'project.remove']);
		expect(asking.question).toMatchObject({ text: 'it was not removed', ok: null });
	});
});
