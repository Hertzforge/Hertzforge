import { afterEach, describe, expect, it, vi } from 'vitest';
import { keepSpecifyShown, SPECIFY_KEY, specifyShown } from './specifySetting';
import { AppState } from './state.svelte';
import { readConfig } from './config';
import { ANALYSIS, moduleOf, offeredIn, shownWorkspaces, STUDIES } from './workspaces';
import type { Workspace } from '$lib/protocol/types';

function storage(held: Record<string, string> = {}) {
	return { held, getItem: (key: string) => held[key] ?? null, setItem: (key: string, value: string) => void (held[key] = value) };
}

const app = () => new AppState(readConfig('?analysis=ws://127.0.0.1:1&control=ws://127.0.0.1:1'));
const FOUR = ['acquire', 'simulate', 'signals', 'report'];
const FIVE = ['acquire', 'simulate', 'signals', 'specify', 'report'];

afterEach(() => vi.unstubAllGlobals());

describe('the setting that shows Specify', () => {
	it('is on until it is turned off, and kept', () => {
		const kept = storage();
		expect(specifyShown(kept)).toBe(true);
		keepSpecifyShown(false, kept);
		expect(kept.held[SPECIFY_KEY]).toBe('false');
		expect(specifyShown(kept)).toBe(false);
		keepSpecifyShown(true, kept);
		expect(specifyShown(kept)).toBe(true);
	});

	it('is on with no storage, or one that refuses', () => {
		const refuses = { getItem: () => { throw new Error('refused'); }, setItem: () => { throw new Error('refused'); } };
		expect(specifyShown(null)).toBe(true);
		expect(specifyShown(refuses)).toBe(true);
		expect(() => keepSpecifyShown(true, refuses)).not.toThrow();
	});

	it('persists to the next launch', () => {
		vi.stubGlobal('localStorage', storage());
		const first = app();
		expect(first.workspaces.map((w) => w.id)).toEqual(FIVE);
		first.showSpecify(false);
		expect(first.workspaces.map((w) => w.id)).toEqual(FOUR);
		expect(app().workspaces.map((w) => w.id)).toEqual(FOUR);
		first.showSpecify(true);
		expect(app().workspaces.map((w) => w.id)).toEqual(FIVE);
	});
});

describe('the rail with Specify', () => {
	it('has it between Analysis and Report, which moves from the fourth key to the fifth', () => {
		expect(shownWorkspaces(true).map((w) => w.id)).toEqual(FOUR);
		expect(shownWorkspaces(true, true).map((w) => w.id)).toEqual(FIVE);
		expect(shownWorkspaces(false, true).map((w) => w.id)).toEqual(['signals', 'specify', 'report']);
	});

	it('opens it by its address when it is on, and Analysis when it is off', () => {
		const a = app();
		a.showSpecify(false);
		a.go('specify');
		expect(a.workspace).toBe(ANALYSIS);
		expect(a.info.title).toBe('Analysis');
		a.showSpecify(true);
		a.go('specify');
		expect(a.workspace).toBe('specify');
		expect(a.info.title).toBe('Specify');
		a.go('geometry');
		expect(a.workspace).toBe(ANALYSIS);
	});

	it('returns to Analysis when it is turned off while it is open', () => {
		const a = app();
		a.showSpecify(true);
		a.go('specify');
		a.showSpecify(false);
		expect(a.workspace).toBe(ANALYSIS);
	});

	it('leaves Analysis every specification operation, on or off', () => {
		expect(STUDIES.has('specify')).toBe(true);
		expect(moduleOf('specify')).toBe(ANALYSIS);
		expect(offeredIn({ modules: ['specify'] as Workspace[] }, ANALYSIS)).toBe(true);
	});
});
