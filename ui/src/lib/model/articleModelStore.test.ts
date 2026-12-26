/**
 * The article model page's store against the golden answers: what it asks, what it keeps when the
 * project is read again, and that a refused model leaves nothing on the page.
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';
import { RequestError } from '$lib/protocol/client.svelte';
import { ArticleModelStore, type ArticleModelClient } from './articleModelStore.svelte';
import { goldenAnswer, overlay } from './articleModelFixtures';

type Asked = [string, Record<string, unknown>];

/** A service that answers with the goldens, `over` in place of some of them. */
function service(over: Record<string, (params: Record<string, unknown>) => unknown> = {}) {
	const asked: Asked[] = [];
	const client: ArticleModelClient = {
		request: async <R>(method: string, params: Record<string, unknown> = {}) => {
			asked.push([method, params]);
			const what = method.replace('article_model.', '');
			if (over[what]) return over[what](params) as R;
			return (what === 'levels' ? overlay({ gauge: 1, drive: 4, ...params }) : goldenAnswer(what)) as R;
		}
	};
	return { asked, store: new ArticleModelStore(client) };
}
const refuse = (message: string) => () => {
	throw new RequestError('refused', message, 'article_model.read');
};

describe('the article model store', () => {
	it('reads the whole model by its name in the project', async () => {
		const { asked, store } = service();
		await store.open('Article Model');
		expect(asked.map(([m]) => m)).toEqual(['read', 'resonances', 'exposure', 'directions', 'levels', 'timeline'].map((m) => `article_model.${m}`));
		for (const [, params] of asked) expect(params).toEqual({ object: 'Article Model' });
		expect(store.parts?.summary.design.name).toBe('Example Bracket');
		expect(store.parts?.timeline?.verdict).toBe('drifted');
		expect(store.loading).toBe(false);
	});

	it('asks for nothing more of a refused model, and drops what it had', async () => {
		let altered = false;
		const { asked, store } = service({ read: () => (altered ? refuse('model.json is not what was written')() : goldenAnswer('read')) });
		await store.open('Article Model');
		altered = true;
		asked.length = 0;
		await store.open('Article Model');
		expect(asked).toHaveLength(1);
		expect(store.refused).toBe('model.json is not what was written');
		expect([store.parts, store.overlay, store.error]).toEqual([null, null, null]);
	});

	it('tells a lost service apart from a refused model', async () => {
		const { store } = service({
			read: () => {
				throw new RequestError('offline', 'The analysis service is not connected.', 'article_model.read');
			}
		});
		await store.open('Article Model');
		expect(store.refused).toBeNull();
		expect(store.error).toContain('not connected');
	});

	it('shows the model when only its ledger is refused', async () => {
		const { store } = service({ timeline: refuse('the check ledger is of another model') });
		await store.open('Article Model');
		expect(store.parts?.timeline).toBeNull();
		expect(store.parts?.timelineError).toContain('another model');
		expect(store.refused).toBeNull();
	});

	it('keeps the gauge, the drive and the levels picked when the same model is read again', async () => {
		const { asked, store } = service();
		await store.open('Article Model');
		await store.choose({ gauge: 3 });
		await store.choose({ drive: 5 });
		store.toggleLevel(0);
		asked.length = 0;
		await store.open('Article Model');
		expect(asked.find(([m]) => m === 'article_model.levels')?.[1]).toEqual({ object: 'Article Model', gauge: 3, drive: 5 });
		expect(store.hidden).toEqual([0]);
		// another object starts from its own defaults
		await store.open('Second Model');
		expect(asked.filter(([m]) => m === 'article_model.levels').at(-1)?.[1]).toEqual({ object: 'Second Model' });
		expect(store.hidden).toEqual([]);
	});

	it('keeps a gauge picked just before a drive', async () => {
		const { asked, store } = service();
		await store.open('Article Model');
		await Promise.all([store.choose({ gauge: 3 }), store.choose({ drive: 5 })]);
		expect(asked.at(-1)?.[1]).toEqual({ object: 'Article Model', gauge: 3, drive: 5 });
		expect([store.overlay?.gauge, store.overlay?.drive]).toEqual([3, 5]);
	});

	it('never takes the last level off the plots', async () => {
		const { store } = service();
		await store.open('Article Model');
		store.toggleLevel(0);
		store.toggleLevel(1);
		expect(store.hidden).toEqual([0]);
		store.showAll();
		expect(store.hidden).toEqual([]);
	});

	it('lets a late answer for an object left behind go', async () => {
		let release: (v: unknown) => void = () => {};
		const { store } = service({ read: (p) => (p.object === 'Slow' ? new Promise((r) => (release = r)) : goldenAnswer('read')) });
		const slow = store.open('Slow');
		await store.open('Article Model');
		release({ ...goldenAnswer('read'), design: { name: 'Left Behind' } });
		await slow;
		expect(store.object).toBe('Article Model');
		expect(store.parts?.summary.design.name).toBe('Example Bracket');
	});

	it('forgets the copy when another model takes the name', async () => {
		let hash = 'sha256:one';
		const { store } = service({ read: () => ({ ...goldenAnswer('read'), content_hash: hash }) });
		await store.open('Article Model');
		await store.copyHash({ writeText: async () => {} });
		await store.open('Article Model');
		expect(store.copied?.hash).toBe('sha256:one');
		hash = 'sha256:two';
		await store.open('Article Model');
		expect(store.copied).toBeNull();
	});

	it('copies the whole hash, and says so when it could not', async () => {
		const { store } = service();
		await store.open('Article Model');
		const written: string[] = [];
		await store.copyHash({ writeText: async (t) => void written.push(t) });
		expect(written).toEqual([goldenAnswer('read').content_hash]);
		expect(store.copied?.ok).toBe(true);
		await store.copyHash({
			writeText: async () => {
				throw new Error('denied');
			}
		});
		expect(store.copied?.ok).toBe(false);
	});
});

describe('the article model goldens', () => {
	it("are asked for as the store asks: by object, or by the model's folder", () => {
		const dir = fileURLToPath(new URL('../../../../schema/golden/', import.meta.url));
		for (const what of ['read', 'levels', 'resonances', 'exposure', 'directions', 'timeline']) {
			const { method, params } = JSON.parse(readFileSync(`${dir}request_article_model_${what}.json`, 'utf-8'));
			expect(method).toBe(`article_model.${what}`);
			expect('object' in params !== 'path' in params, what).toBe(true);
		}
	});
});
