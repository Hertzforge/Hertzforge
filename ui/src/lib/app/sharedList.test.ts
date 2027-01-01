/** The list that several windows read and write: no change of one is lost to another's, and a storage that is full or damaged is said. */
import { describe, expect, it } from 'vitest';
import { SharedList } from './sharedList.svelte';

type Each = { id: string; n?: number; why?: string };
const KEY = 'test.list';

/** One browser's storage, and each window's view of it, which hears of another's write only once it is told. */
function browser() {
	const at = { raw: null as string | null, full: false };
	let last: Promise<unknown> = Promise.resolve();
	const views: { raw: string | null }[] = [];
	// by the time a window has the lock, it has heard of what was written under it
	const locks = { request: (_: string, act: () => unknown) => (last = last.then(() => (views.forEach((v) => (v.raw = at.raw)), act()))) } as unknown as LockManager;
	const list = (with_: LockManager | null = locks) => {
		const view = { raw: at.raw };
		views.push(view);
		const storage = {
			getItem: () => view.raw,
			setItem: (_: string, to: string) => {
				if (at.full) throw new Error('QuotaExceededError');
				at.raw = view.raw = to;
			}
		} as unknown as Storage;
		return new SharedList<Each>(storage, KEY, (e) => e.id, (e) => typeof e.id === 'string', with_, 0);
	};
	const tell = () => views.forEach((v) => (v.raw = at.raw));
	const rest = async () => {
		for (let n = 0; n < 20; n++) await new Promise((done) => setTimeout(done, 0));
	};
	return { at, list, rest, tell, ids: () => (JSON.parse(at.raw ?? '[]') as Each[]).map((e) => e.id) };
}
const plus = (each: Each) => (all: Each[]) => [...all, each];
const without = (id: string) => (all: Each[]) => all.filter((e) => e.id !== id);
const change = (id: string, to: Partial<Each>) => (all: Each[]) => all.map((e) => (e.id === id ? { ...e, ...to } : e));

describe('a list that several windows share', () => {
	it('is changed at once in this window, and in the storage in its turn', async () => {
		const b = browser();
		const one = b.list();
		one.change(plus({ id: 'a' }));
		expect([one.all, b.at.raw]).toEqual([[{ id: 'a' }], null]);
		await b.rest();
		expect(b.ids()).toEqual(['a']);
	});

	it('keeps every change that windows make at the same moment, each to its own entry and its own part of one', async () => {
		const b = browser();
		b.list().change((all) => [...all, { id: 'x' }, { id: 'y', why: 'was' }]);
		await b.rest();
		const [one, two, three] = [b.list(), b.list(), b.list()];
		one.change(plus({ id: 'a' }));
		two.change(plus({ id: 'b' }));
		three.change(without('x'));
		one.change(change('y', { n: 1 }));
		two.change(change('y', { why: undefined }));
		three.change(change('x', { n: 9 }));
		await b.rest();
		expect(JSON.parse(b.at.raw!)).toEqual([{ id: 'y', n: 1 }, { id: 'a' }, { id: 'b' }]);
		b.tell();
		for (const each of [one, two, three]) expect(each.sync().map((e) => e.id)).toEqual(['y', 'a', 'b']);
	});

	it('is written there and then where the browser has no locks, and as the page is left', () => {
		const b = browser();
		b.list(null).change(plus({ id: 'a' }));
		expect(b.ids()).toEqual(['a']);
		const one = b.list();
		one.change(plus({ id: 'b' }));
		one.flush();
		expect(b.ids()).toEqual(['a', 'b']);
	});

	it('says that the storage is full, and shares what it kept once there is room', async () => {
		const b = browser();
		const [one, two] = [b.list(), b.list()];
		b.at.full = true;
		one.change(plus({ id: 'a' }));
		await b.rest();
		expect([one.trouble, one.all, two.sync()]).toEqual(['full', [{ id: 'a' }], []]);
		b.at.full = false;
		two.change(plus({ id: 'b' }));
		await b.rest();
		one.retry();
		await b.rest();
		expect([one.trouble, b.ids()]).toEqual([null, ['b', 'a']]);
	});

	it.each(['[{"id": "a"', '{"id": "a"}'])('that is damaged is said, and is made again from what this window knew (%s)', async (raw) => {
		const b = browser();
		const one = b.list();
		one.change(plus({ id: 'a' }));
		await b.rest();
		b.at.raw = raw;
		b.tell();
		expect(one.sync()).toEqual([{ id: 'a' }]);
		expect(one.trouble).toBe('damaged');
		one.retry();
		one.change(plus({ id: 'b' }));
		await b.rest();
		expect([b.ids(), one.trouble]).toEqual([['a', 'b'], 'damaged']);
		one.heard();
		expect(one.trouble).toBeNull();
		// a page opened on a damaged one says so too
		b.at.raw = raw;
		expect(b.list().trouble).toBe('damaged');
	});
});
